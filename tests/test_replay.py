"""Replay training mode: clock hand-over, ordered re-publishing, read cap, stop/restore, scoring, guards."""
from __future__ import annotations

import asyncio
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-replay-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "1")

import pytest  # noqa: E402

from tankerwatch import replay  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import Fill, Position, PricePoint, Signal, clock_offset, realnow, set_clock_offset, utcnow  # noqa: E402

T0 = datetime(2026, 3, 1, tzinfo=timezone.utc)      # history: 10 days of hourly bars from here
DAYS = 10
SYMBOLS = ("USO", "BNO", "CL=F", "BZ=F")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clean_clock(monkeypatch):
    set_clock_offset(None)
    monkeypatch.setattr(replay, "_active", None)
    monkeypatch.setattr(replay, "_sessions", {})
    monkeypatch.setitem(settings.data["trading"], "live_enabled", False)
    yield
    set_clock_offset(None)


class FakeBus:
    """Collects (topic, data, clock_at_publish) so ordering vs the clock can be checked."""

    def __init__(self):
        self.events: list[tuple[str, object, datetime]] = []

    async def publish(self, topic, data):
        self.events.append((topic, data, utcnow()))

    def of(self, topic):
        return [(d, c) for t, d, c in self.events if t == topic]


def uso_close(ts: datetime) -> float:
    h = int((ts - T0).total_seconds() // 3600)
    return round(70.0 + 0.05 * h + (1.0 if h % 7 == 0 else 0.0), 2)


async def seed(db: Database, positions: bool = True) -> None:
    bars = []
    for h in range(DAYS * 24 + 1):
        ts = T0 + timedelta(hours=h)
        base = uso_close(ts)
        for sym, mult in zip(SYMBOLS, (1.0, 0.42, 0.9, 0.95)):
            bars.append(PricePoint(symbol=sym, ts=ts, open=base * mult, high=base * mult, low=base * mult,
                                   close=round(base * mult, 2), source="yahoo:1h"))
    await db.add_prices(bars)
    if positions:
        rows = []
        for h in range(0, DAYS * 24, 3):
            ts = T0 + timedelta(hours=h)
            rows.append(Position(mmsi=100, ts=ts, lat=25.0, lon=55.0 + h * 0.01, sog_kn=12.0, draught_m=20.0, source="aisstream"))
            rows.append(Position(mmsi=200, ts=ts, lat=29.0, lon=-94.0 - h * 0.01, sog_kn=0.2, draught_m=19.0, source="aisstream"))
        await db.add_positions(rows)
    await db.add_signal(Signal(ts=T0 + timedelta(days=3, hours=1), name="supply", value=0.6, direction="long", strength=0.6))


@pytest.fixture()
def seeded(tmp_path: Path):
    db = run(Database(tmp_path / "replay.sqlite").connect())
    run(seed(db))
    yield db
    run(db.close())


# ------------------------------------------------------------------------------------ the replay itself
def test_replay_plays_two_days_in_order_and_restores_the_clock(seeded: Database):
    bus = FakeBus()
    start, end = T0 + timedelta(days=2), T0 + timedelta(days=4) - timedelta(seconds=1)
    prior = timedelta(minutes=17)                      # whatever offset was in force before (e.g. the simulator's)

    async def go():
        set_clock_offset(prior)
        s = await replay.start_replay(seeded, start.isoformat(), end.isoformat(), 600, ["USO", "CL=F"], bus=bus,
                                      tick_real_seconds=0.02)
        assert replay.current_id() == s.id and replay.active() is s
        # the clock jumped: utcnow() == start (within a few ms)
        assert abs((utcnow() - start).total_seconds()) < 1.0
        assert s.status == "running" and s.pct < 5
        # the read cap hides everything after the replay clock while it runs
        await asyncio.sleep(0.15)
        clock = utcnow()
        assert start < clock < end
        lp = await seeded.latest_price("USO")
        assert lp is not None and lp.ts <= clock
        assert all(p.ts <= clock for p in await seeded.latest_positions(max_age_hours=24 * 30))
        assert (await seeded.signals())[-1].ts <= clock if await seeded.signals() else True
        status = s.status_dict()
        assert status["running"] and status["replay_id"] == s.id and 0 < status["pct"] < 100
        kv = await seeded.get_kv("sim:replay")
        assert kv and s.id in kv
        # 2 days at x600 = 48 sim hours / 10 sim h per real second ~ 4.8 s
        await s.wait(timeout=20)
        return s

    s = run(go())
    assert s.status == "done" and s.pct == 100.0
    assert replay.current_id() is None and replay.active() is None
    assert clock_offset() == prior                     # restored to what it was
    prices = bus.of("price")
    assert prices, "bars were re-published"
    # all bars inside the window, both symbols, strictly ordered by ts, none beyond the clock at publish time
    ts_list = [b.ts for b, _ in prices]
    assert ts_list == sorted(ts_list)
    assert ts_list[0] == start and ts_list[-1] <= end
    assert {b.symbol for b, _ in prices} == {"USO", "CL=F"}
    assert all(b.ts <= clock_at for b, clock_at in prices)
    assert all(isinstance(b, PricePoint) for b, _ in prices)
    assert len(prices) == s.bars_published == 48 * 2
    # stored positions in the window went out too (none beyond the clock), and the stored signal once
    pos = bus.of("position")
    assert pos and all(start <= p.ts <= end for p, _ in pos) and all(p.ts <= c for p, c in pos)
    assert [p.ts for p, _ in pos] == sorted(p.ts for p, _ in pos)
    assert len(bus.of("signal")) == 1
    sims = [d for d, _ in bus.of("sim")]
    assert sims[0]["event"] == "replay_started" and sims[-1]["event"] == "replay_done"
    assert any(d["event"] == "replay_tick" and d["replay_id"] == s.id and 0 < d["pct"] < 100 for d in sims)
    assert all(d["clock"] <= end.isoformat() for d in sims)
    rec = run(_kv(seeded, f"sim:replay:{s.id}"))
    assert rec["status"] == "done" and rec["bars_published"] == 96


async def _kv(db, key):
    import json
    return json.loads(await db.get_kv(key))


class FakeSim:
    """Simulator stand-in with the clock-ownership protocol (release/reclaim/set_speed) and a running task."""

    class _Task:
        def done(self):
            return False

    def __init__(self):
        self.speed_factor = 60.0
        self.owns_clock = True
        self.sim_time = realnow() + timedelta(days=40)
        self._task = self._Task()
        self.calls: list[str] = []

    def release_clock(self):
        self.calls.append("release")
        self.owns_clock = False
        self.speed_factor = 0.0

    def reclaim_clock(self, resume=True):
        self.calls.append(f"reclaim:{resume}")
        self.owns_clock = True
        set_clock_offset(self.sim_time - realnow())

    def set_speed(self, f):
        self.calls.append(f"speed:{f}")
        self.speed_factor = float(f)
        return self.speed_factor


def test_stop_restores_simulator_clock_and_speed(seeded: Database):
    bus = FakeBus()
    sim = FakeSim()

    async def go():
        set_clock_offset(sim.sim_time - realnow())          # the simulator is 40 days ahead and owns the clock
        s = await replay.start_replay(seeded, "2026-03-02", "2026-03-09", 600, bus=bus, simulator=sim,
                                      tick_real_seconds=0.02)
        assert sim.owns_clock is False and sim.speed_factor == 0.0 and sim.calls == ["release"]
        assert abs((utcnow() - datetime(2026, 3, 2, tzinfo=timezone.utc)).total_seconds()) < 1.0
        await asyncio.sleep(0.2)
        mid = s.status_dict()
        assert mid["running"] and 0 < mid["pct"] < 100
        out = await s.stop("test")
        return s, out

    s, out = run(go())
    assert out["status"] == "stopped" and s.status == "stopped" and not s.running
    assert replay.active() is None and replay.current_id() is None
    assert sim.owns_clock is True and sim.speed_factor == 60.0
    assert sim.calls == ["release", "reclaim:False", "speed:60.0"]
    # the clock is the simulator's own time again (sim_time - realnow())
    assert abs((utcnow() - sim.sim_time).total_seconds()) < 2.0
    assert run(replay.stop_active()) is False                       # nothing running: idempotent
    sims = [d for d, _ in bus.of("sim")]
    assert sims[-1]["event"] == "replay_stopped" and sims[-1]["reason"] == "test"
    assert 0 < s.bars_published < len(s.bars)


def test_real_simulator_clock_protocol(seeded: Database):
    """The real connector (not started) is paused and gets its speed back; a prior offset is restored."""
    from tankerwatch.ingest.simulator import SimulatorConnector
    sim = SimulatorConnector(fleet_size=4, aircraft=2, seed=1, speed_factor=120.0)
    bus = FakeBus()

    async def go():
        set_clock_offset(timedelta(hours=3))
        s = await replay.start_replay(seeded, "2026-03-02", "2026-03-03", 600, bus=bus, simulator=sim, tick_real_seconds=0.02)
        assert sim.paused and sim.owns_clock is False and sim.speed_factor == 0.0
        await asyncio.sleep(0.05)
        await s.stop()
    run(go())
    assert sim.owns_clock is True and sim.speed_factor == 120.0 and not sim.paused
    assert clock_offset() == timedelta(hours=3)                     # not running => prior offset comes back
    st = sim.clock_state()
    assert st["factor"] == 120.0 and st["paused"] is False and st["running"] is False
    assert sim.set_speed(5000) == 600.0 and sim.set_speed(-3) == 0.0 and sim.paused
    assert sim.resume() == 600.0 or sim.resume() == 120.0


# ------------------------------------------------------------------------------------ scoring
def test_score_from_fills_and_benchmark(seeded: Database):
    bus = FakeBus()
    start, end = T0 + timedelta(days=2), T0 + timedelta(days=4) - timedelta(seconds=1)
    first, last = uso_close(start), uso_close(T0 + timedelta(days=3, hours=23))

    async def go():
        s = await replay.start_replay(seeded, start.isoformat(), end.isoformat(), 600, bus=bus, tick_real_seconds=0.02)
        rid = s.id
        # Donald buys 100 USO at the first replayed close and sells at the last; the bot never trades;
        # jeffrey buys 10 and holds (marked at the last close). Stamped with the replay id by db.add_fill.
        await seeded.add_fill(Fill(order_id="d1", ts=start, symbol="USO", side="buy", qty=100, price=first, commission=0.0,
                                   account="donald"))
        await seeded.add_fill(Fill(order_id="d2", ts=end - timedelta(hours=1), symbol="USO", side="sell", qty=100,
                                   price=last, commission=0.0, account="donald"))
        await seeded.add_fill(Fill(order_id="j1", ts=start, symbol="USO", side="buy", qty=10, price=first, commission=1.0,
                                   account="jeffrey"))
        # equity rows inside the window (what the scheduler's snapshot job would have written)
        await seeded.add_equity(start + timedelta(hours=6), 100_000.0 - 100 * first + 100 * (first - 2.0), 100_000.0 - 100 * first,
                                account="donald")
        await s.wait(timeout=20)
        return s, await s.score()

    s, sc = run(go())
    assert sc["replay_id"] == s.id and sc["status"] == "done"
    assert set(sc["accounts"]) >= {"donald", "bot", "jeffrey"}
    d = sc["accounts"]["donald"]
    exp_end = 100_000.0 - 100 * first + 100 * last
    assert d["start_equity"] == 100_000.0 and abs(d["end_equity"] - exp_end) < 0.01
    assert abs(d["return_pct"] - (exp_end / 100_000.0 - 1) * 100) < 1e-6
    assert d["n_trades"] == 2 and d["buys"] == 1 and d["sells"] == 1 and d["hit_rate"] == (1.0 if last > first else 0.0)
    assert d["max_drawdown_pct"] > 0            # the stored equity dip of 200 USD shows up
    b = sc["accounts"]["bot"]
    assert b["n_trades"] == 0 and b["return_pct"] == 0.0 and b["end_equity"] == 100_000.0
    j = sc["accounts"]["jeffrey"]
    assert j["n_trades"] == 1 and j["open_positions"] == {"USO": 10.0}
    assert abs(j["end_equity"] - (100_000.0 - 10 * first - 1.0 + 10 * last)) < 0.01
    bench = sc["benchmark_uso"]
    shares = int(100_000.0 // first)
    assert bench["shares"] == shares and bench["first_close"] == first and bench["last_close"] == last
    assert abs(bench["end_equity"] - (100_000.0 - shares * first + shares * last)) < 0.01
    assert bench["return_pct"] == round(((100_000.0 - shares * first + shares * last) / 100_000.0 - 1) * 100, 4)
    assert bench["max_drawdown_pct"] >= 0 and bench["bars"] == 48
    assert sc["donald"] == d and sc["bot"] == b and "donald" in sc["verdict"] and "bot: no trades" in sc["verdict"]
    assert sc["window"]["start"] == start.isoformat() and sc["window"]["bars"] == 48 * 4


def test_max_drawdown_helper():
    assert replay.max_drawdown_pct([100, 110, 99, 120, 60, 130]) == 50.0
    assert replay.max_drawdown_pct([100, 101, 102]) == 0.0
    assert replay.max_drawdown_pct([]) == 0.0


# ------------------------------------------------------------------------------------ guards
def test_refused_while_live_enabled_or_busy(seeded: Database):
    bus = FakeBus()

    async def go():
        settings.data["trading"]["live_enabled"] = True
        with pytest.raises(replay.ReplayRefused) as ei:
            await replay.start_replay(seeded, "2026-03-02", speed=600, bus=bus)
        assert ei.value.status == 409
        settings.data["trading"]["live_enabled"] = False
        s = await replay.start_replay(seeded, "2026-03-02", "2026-03-05", 600, bus=bus, tick_real_seconds=0.02)
        with pytest.raises(replay.ReplayRefused):
            await replay.start_replay(seeded, "2026-03-02", "2026-03-05", 600, bus=bus)
        await s.stop()
    run(go())
    assert clock_offset() == timedelta(0)


def test_422_when_start_precedes_history(seeded: Database):
    async def go():
        with pytest.raises(replay.ReplayUncovered) as ei:
            await replay.start_replay(seeded, "2026-02-20", speed=600, bus=FakeBus())
        return ei.value

    e = run(go())
    assert e.status == 422 and e.earliest == T0 and "2026-03-01" in str(e)
    assert clock_offset() == timedelta(0)

    async def empty():
        db = await Database(_TMP / "empty.sqlite").connect()
        try:
            with pytest.raises(replay.ReplayUncovered):
                await replay.start_replay(db, "2026-03-02", speed=600, bus=FakeBus())
        finally:
            await db.close()
    run(empty())


def test_parse_and_clamp_helpers():
    assert replay.parse_when("2026-03-02") == datetime(2026, 3, 2, tzinfo=timezone.utc)
    assert replay.parse_when("2026-03-02", end_of_day=True) == datetime(2026, 3, 2, 23, 59, 59, tzinfo=timezone.utc)
    assert replay.parse_when("2026-03-02T12:30:00Z") == datetime(2026, 3, 2, 12, 30, tzinfo=timezone.utc)
    assert replay.clamp_speed(0) == 1.0 and replay.clamp_speed(10_000) == 600.0 and replay.clamp_speed("x") == 60.0
    with pytest.raises(replay.ReplayError):
        replay.parse_when("not a date")


# ------------------------------------------------------------------------------------ HTTP
@pytest.fixture()
def client(tmp_path: Path):
    from fastapi.testclient import TestClient
    import tankerwatch.db as dbmod
    from tankerwatch import api as api_mod
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(tmp_path)
    settings.data["data_mode"] = "simulation"
    dbmod._db = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        c.portal_db = app.state.db  # type: ignore[attr-defined]
        yield c
    dbmod._db = None


def test_http_replay_lifecycle(client):
    db = client.portal_db
    client.portal.call(seed, db)          # seed through the app's own event loop
    assert client.get("/api/sim/replay/status").status_code == 404
    r = client.post("/api/sim/replay", json={"start": "2026-01-01", "speed": 600})
    assert r.status_code == 422 and "2026-03-01" in str(r.json()["detail"])
    r = client.post("/api/sim/replay", json={"start": "2026-03-02", "end": "2026-03-03", "speed": 600, "symbols": ["USO"]})
    assert r.status_code == 200, r.text
    body = r.json()
    rid = body["replay_id"]
    assert body["status"] == "running" and body["speed"] == 600.0 and body["symbols"] == ["USO"]
    assert client.post("/api/sim/replay", json={"start": "2026-03-02", "speed": 600}).status_code == 409
    st = client.get("/api/sim/replay/status").json()
    assert st["replay_id"] == rid
    assert client.get(f"/api/sim/replay/{rid}").json()["replay_id"] == rid
    status = client.get("/api/status").json()
    assert status["simulated_clock"] is True and status["ts"].startswith("2026-03-0")
    # the read API is capped at the replay clock
    pr = client.get("/api/prices?symbol=USO").json()
    assert pr["latest"] is None or replay.parse_when(pr["latest"]["ts"]) <= replay.parse_when(status["ts"])
    assert all(replay.parse_when(pt["ts"] if isinstance(pt, dict) else pt[0]) <= replay.parse_when(status["ts"])
               for pt in pr["points"])
    time.sleep(0.3)
    r = client.post(f"/api/sim/replay/{rid}/stop")
    assert r.status_code == 200 and r.json()["status"] == "stopped"
    assert client.post("/api/sim/replay/stop").status_code == 404
    sc = client.get(f"/api/sim/replay/{rid}/score").json()
    assert sc["replay_id"] == rid and "benchmark_uso" in sc and "donald" in sc["accounts"]
    assert client.get("/api/sim/replay/nope/score").status_code == 404
    assert client.get("/api/status").json()["simulated_clock"] is False
    # 409 over HTTP while live trading is enabled
    settings.data["trading"]["live_enabled"] = True
    try:
        assert client.post("/api/sim/replay", json={"start": "2026-03-02", "speed": 600}).status_code == 409
    finally:
        settings.data["trading"]["live_enabled"] = False


# ------------------------------------------------------------------------------------ step mode + notes
def test_step_mode_holds_until_note_then_plays_exactly_one_day(seeded: Database):
    bus = FakeBus()
    start = T0 + timedelta(days=2)

    async def go():
        s = await replay.start_replay(seeded, start.isoformat(), (T0 + timedelta(days=6)).isoformat(), None, ["USO"],
                                      bus=bus, mode="step", tick_real_seconds=0.02)
        assert s.mode == "step" and s.waiting and s.speed == replay.STEP_SPEED
        st = s.status_dict()
        assert st["mode"] == "step" and st["waiting"] is True and st["day"] == "2026-03-03"
        await asyncio.sleep(0.1)
        assert s.clock == start and utcnow() - start < timedelta(seconds=1)      # the clock holds
        assert s.bars_published == 1                                             # only the bar stamped at start
        with pytest.raises(replay.ReplayRefused) as ei:                          # no donald note yet
            await s.step()
        assert ei.value.status == 409 and "note" in str(ei.value)
        with pytest.raises(replay.ReplayError) as ei2:
            await s.note("donald", "   ")
        assert ei2.value.status == 422
        rec = await s.note("donald", "Decision: hold\nReason: nothing fresh\nWrong if: WTI breaks 75")
        assert rec["ts"] == start.isoformat() and rec["account"] == "donald"      # stamped with the REPLAY clock
        st = await s.step()
        # one trading day = to the end of the day holding the next stored bar (hourly bars: the rest of day 1)
        assert st["waiting"] is False and st["step_target"] == "2026-03-03T23:59:59+00:00"
        with pytest.raises(replay.ReplayRefused):
            await s.step()                                                       # still playing
        for _ in range(200):
            await asyncio.sleep(0.05)
            if s.waiting:
                break
        assert s.waiting and s.running
        assert s.clock == datetime(2026, 3, 3, 23, 59, 59, tzinfo=timezone.utc)   # exactly one trading day
        published = [b.ts for b, _ in bus.of("price")]
        assert published[-1] == datetime(2026, 3, 3, 23, tzinfo=timezone.utc) and published == sorted(published)
        assert len(published) == 24                                                # 00:00 .. 23:00 of day 1, USO only
        assert all(b.ts <= s.clock for b, _ in bus.of("price"))
        assert (await seeded.latest_price("USO")).ts <= s.clock
        # still day 1 (hourly bars): the 00:00 note covers it, so a second note is optional; write one anyway
        await s.note("Donald", "Decision: buy USO\nReason: draw\nWrong if: build")
        await s.step()
        for _ in range(200):
            await asyncio.sleep(0.05)
            if s.waiting:
                break
        assert s.clock == datetime(2026, 3, 4, 23, 59, 59, tzinfo=timezone.utc) and s.steps == 2
        with pytest.raises(replay.ReplayRefused) as ei3:                         # day 2 has no note yet
            await s.step()
        assert "2026-03-04" in str(ei3.value)
        events = [d["event"] for d, _ in bus.of("sim")]
        assert events.count("replay_step") == 2 and events.count("replay_waiting") == 2 and "replay_note" in events
        out = await s.stop()
        sc = await s.score()
        return s, out, sc

    s, out, sc = run(go())
    assert out["status"] == "stopped" and out["waiting"] is False
    assert sc["mode"] == "step" and [n["account"] for n in sc["notes"]] == ["donald", "donald"]
    assert sc["notes"][0]["ts"] == start.isoformat() and sc["notes"][1]["ts"] == "2026-03-03T23:59:59+00:00"
    assert "Decision: buy USO" in sc["notes"][1]["text"]
    # notes are append-only rows in replay_notes stamped with the replay clock
    rows = run(seeded.replay_notes(s.id))
    assert len(rows) == 2 and rows[0]["replay_id"] == s.id
    # a finished replay refuses notes and steps
    with pytest.raises(replay.ReplayRefused):
        run(s.note("donald", "late"))
    with pytest.raises(replay.ReplayRefused):
        run(s.step())


def test_free_mode_has_no_steps(seeded: Database):
    async def go():
        s = await replay.start_replay(seeded, "2026-03-02", "2026-03-03", 600, bus=FakeBus(), tick_real_seconds=0.02)
        assert s.mode == "free" and s.status_dict()["waiting"] is False
        with pytest.raises(replay.ReplayRefused):
            await s.step()
        await s.stop()
    run(go())


def test_http_step_mode_and_404_detail(client):
    db = client.portal_db
    client.portal.call(seed, db)
    r = client.get("/api/sim/replay/none")
    assert r.status_code == 404 and r.json()["detail"] == "no replay with id none"
    r = client.post("/api/sim/replay", json={"start": "2026-03-03", "end": "2026-03-06", "mode": "step", "symbols": ["USO", "BNO"]})
    assert r.status_code == 200, r.text
    rid = r.json()["replay_id"]
    st = client.get(f"/api/sim/replay/{rid}").json()
    assert st["mode"] == "step" and st["waiting"] is True and st["speed"] == 600.0
    assert client.post(f"/api/sim/replay/{rid}/step").status_code == 409
    assert client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": ""}).status_code == 422
    n = client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": "Decision: hold"})
    assert n.status_code == 200 and n.json()["ts"] == "2026-03-03T00:00:00+00:00"
    r = client.post(f"/api/sim/replay/{rid}/step")
    assert r.status_code == 200 and r.json()["waiting"] is False
    for _ in range(100):
        time.sleep(0.1)
        st = client.get(f"/api/sim/replay/{rid}").json()
        if st["waiting"]:
            break
    assert st["waiting"] is True and st["clock"] == "2026-03-03T23:59:59+00:00" and st["status"] == "running"
    assert client.get("/api/status").json()["ts"].startswith("2026-03-03T23:59:59")
    assert client.post(f"/api/sim/replay/{rid}/stop").json()["status"] == "stopped"
    sc = client.get(f"/api/sim/replay/{rid}/score").json()
    assert sc["notes"] and sc["notes"][0]["account"] == "donald"
    assert client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": "x"}).status_code == 409
    assert client.post("/api/sim/replay/none/step").status_code == 404
