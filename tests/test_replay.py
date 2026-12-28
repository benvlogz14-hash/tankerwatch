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
from tankerwatch.models import (Fill, Position, PricePoint, Signal, clock_offset, read_cap, read_cap_pin, realnow,  # noqa: E402
                                set_clock_offset, set_read_cap_pin, utcnow)

T0 = datetime(2026, 3, 1, tzinfo=timezone.utc)      # history: 10 days of hourly bars from here
DAYS = 10
SYMBOLS = ("USO", "BNO", "CL=F", "BZ=F")


def run(coro):
    return asyncio.run(coro)


async def wait_moving(s, timeout: float = 5.0) -> None:
    """Wait until a free-running replay's clock has moved past its start (the start-of-day analytics recompute
    of finding 11 runs first, so the first tick can come a few hundred ms after the start)."""
    t0 = time.monotonic()
    while s.running and s.clock <= s.start and time.monotonic() - t0 < timeout:
        await asyncio.sleep(0.02)


@pytest.fixture(autouse=True)
def _clean_clock(monkeypatch):
    set_clock_offset(None)
    monkeypatch.setattr(replay, "_active", None)
    monkeypatch.setattr(replay, "_sessions", {})
    monkeypatch.setitem(settings.data["trading"], "live_enabled", False)
    set_read_cap_pin(None)
    yield
    set_clock_offset(None)
    set_read_cap_pin(None)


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
    # seen once: after a failed step-mode test this close() never returned and the whole run hung
    run(asyncio.wait_for(db.close(), 10))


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
        await wait_moving(s)
        await asyncio.sleep(0.1)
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
    # the stored signal once, plus one the replay computed per simulated day (finding 11), none twice
    sig_ts = [d.ts for d, _ in bus.of("signal")]
    assert len(sig_ts) == 3 and len(set(sig_ts)) == 3 and sum(d.name == "supply" for d, _ in bus.of("signal")) == 1
    assert s.signals_published == 3
    assert len(bus.of("region_stats")) == 2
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
        await wait_moving(s)
        await asyncio.sleep(0.1)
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
    # Donald's (13): buy-and-hold enters at the first bar AFTER the start, the first fill a trader could get
    bfirst = uso_close(start + timedelta(hours=1))
    shares = int(100_000.0 // bfirst)
    assert bench["entry_after"] == start.isoformat()
    assert bench["shares"] == shares and bench["first_close"] == bfirst and bench["last_close"] == last
    assert abs(bench["end_equity"] - (100_000.0 - shares * bfirst + shares * last)) < 0.01
    assert bench["return_pct"] == round(((100_000.0 - shares * bfirst + shares * last) / 100_000.0 - 1) * 100, 4)
    assert bench["max_drawdown_pct"] >= 0 and bench["bars"] == 47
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
    """Finding 4b: the start hold is 23:59:59 of the start day and every step lands on the next trading day's
    23:59:59; finding 6: a step needs a donald note stamped with the CURRENT hold clock."""
    bus = FakeBus()
    start = T0 + timedelta(days=2)
    hold0 = datetime(2026, 3, 3, 23, 59, 59, tzinfo=timezone.utc)

    async def go():
        s = await replay.start_replay(seeded, start.isoformat(), (T0 + timedelta(days=6)).isoformat(), None, ["USO"],
                                      bus=bus, mode="step", tick_real_seconds=0.02)
        assert s.mode == "step" and s.waiting and s.speed == replay.STEP_SPEED
        st = s.status_dict()
        assert st["mode"] == "step" and st["waiting"] is True and st["day"] == "2026-03-03"
        assert st["clock"] == hold0.isoformat() and st["hold_clock"] == hold0.isoformat()
        assert st["final"] is False and st["ended_at"] is None
        await asyncio.sleep(0.1)
        assert s.clock == hold0 and abs((utcnow() - hold0).total_seconds()) < 1.0      # the clock holds at end of day
        assert s.bars_published == 24                                                 # the whole start day is visible
        assert (await seeded.latest_price("USO")).ts == datetime(2026, 3, 3, 23, tzinfo=timezone.utc)
        with pytest.raises(replay.ReplayRefused) as ei:                               # no donald note yet
            await s.step()
        assert ei.value.status == 409 and "note" in str(ei.value)
        with pytest.raises(replay.ReplayError) as ei2:
            await s.note("donald", "   ")
        assert ei2.value.status == 422
        # finding 6: a note from the same DATE but not the hold instant does not count
        await seeded.add_replay_note(s.id, hold0 - timedelta(hours=5), "donald", "earlier today")
        assert await s.has_note_at_hold("donald") is False
        with pytest.raises(replay.ReplayRefused):
            await s.step()
        # Jeffrey's rehearsal 1: a note from jeffrey unlocks the step too (DECIDERS), the bot's never does
        await seeded.add_replay_note(s.id, hold0, "bot", "a bot note is not a decision")
        with pytest.raises(replay.ReplayRefused):
            await s.step()
        rec_j = await s.note("jeffrey", "Decision: hold\nReason: not ready\nWrong if: it rallies")
        assert rec_j["account"] == "jeffrey" and await s.has_note_at_hold("jeffrey") is True
        assert await s.has_note_at_hold("donald") is False
        rec = await s.note("donald", "Decision: hold\nReason: nothing fresh\nWrong if: WTI breaks 75")
        assert rec["ts"] == hold0.isoformat() and rec["account"] == "donald"          # stamped with the hold clock
        assert await s.has_note_at_hold("donald") is True
        st = await s.step()
        assert st["waiting"] is False and st["step_target"] == "2026-03-04T23:59:59+00:00"
        with pytest.raises(replay.ReplayRefused):
            await s.step()                                                            # still playing
        for _ in range(200):
            await asyncio.sleep(0.05)
            if s.waiting:
                break
        assert s.waiting and s.running
        hold1 = datetime(2026, 3, 4, 23, 59, 59, tzinfo=timezone.utc)
        assert s.clock == hold1 and s.hold_clock == hold1                               # exactly one trading day
        published = [b.ts for b, _ in bus.of("price")]
        assert published[-1] == datetime(2026, 3, 4, 23, tzinfo=timezone.utc) and published == sorted(published)
        assert len(published) == 48                                                   # two days of hourly USO bars
        assert all(b.ts <= s.clock for b, _ in bus.of("price"))
        assert (await seeded.latest_price("USO")).ts <= s.clock
        # the note of the first hold does not carry over to the second (finding 6)
        with pytest.raises(replay.ReplayRefused) as ei3:
            await s.step()
        assert "2026-03-04" in str(ei3.value)
        await s.note("Donald", "Decision: buy USO\nReason: draw\nWrong if: build")
        await s.step()
        for _ in range(200):
            await asyncio.sleep(0.05)
            if s.waiting:
                break
        assert s.clock == datetime(2026, 3, 5, 23, 59, 59, tzinfo=timezone.utc) and s.steps == 2
        for _ in range(100):                      # `waiting` turns true just before the event for it is published
            events = [d["event"] for d, _ in bus.of("sim")]
            if events.count("replay_waiting") == 3:
                break
            await asyncio.sleep(0.02)
        assert events.count("replay_step") == 2 and events.count("replay_waiting") == 3 and "replay_note" in events
        # finding 11: analytics were recomputed at every hold (start + 2 steps), stamped with the hold clock
        rs = [d for d, _ in bus.of("region_stats")]
        assert len(rs) == 3 and all(any(r.region == "GLOBAL" for r in rows) for rows in rs)
        assert [rows[0].ts for rows in rs] == [hold0, hold1, s.clock]
        stored = await seeded.region_stats(region="GLOBAL")
        assert stored and stored[-1].ts == s.clock
        sigs = await seeded.signals()
        assert sigs and abs((sigs[-1].ts - s.clock).total_seconds()) < 2
        assert len([d for d, _ in bus.of("signal") if abs((d.ts - hold0).total_seconds()) < 2]) >= 1
        out = await s.stop()
        sc = await s.score()
        return s, out, sc

    s, out, sc = run(go())
    assert out["status"] == "stopped" and out["waiting"] is False and out["final"] is True
    assert out["ended_at"] == "2026-03-05T23:59:59+00:00" == out["clock"]
    assert sc["mode"] == "step" and [n["account"] for n in sc["notes"]] == ["donald", "bot", "jeffrey", "donald", "donald"]
    assert sc["notes"][3]["ts"] == "2026-03-03T23:59:59+00:00" and sc["notes"][4]["ts"] == "2026-03-04T23:59:59+00:00"
    assert "Decision: buy USO" in sc["notes"][4]["text"]
    rows = run(seeded.replay_notes(s.id))
    assert len(rows) == 5 and rows[0]["replay_id"] == s.id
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
    assert st["clock"] == "2026-03-03T23:59:59+00:00" == st["hold_clock"] and st["final"] is False
    n = client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": "Decision: hold"})
    assert n.status_code == 200 and n.json()["ts"] == "2026-03-03T23:59:59+00:00"
    r = client.post(f"/api/sim/replay/{rid}/step")
    assert r.status_code == 200 and r.json()["waiting"] is False
    for _ in range(100):
        time.sleep(0.1)
        st = client.get(f"/api/sim/replay/{rid}").json()
        if st["waiting"]:
            break
    assert st["waiting"] is True and st["clock"] == "2026-03-04T23:59:59+00:00" and st["status"] == "running"
    assert client.get("/api/status").json()["ts"].startswith("2026-03-04T23:59:59")
    # finding 1: a 'so far' score while running (never 409), to the clock
    sc = client.get(f"/api/sim/replay/{rid}/score").json()
    assert sc["final"] is False and sc["window"]["as_of"] == "2026-03-04T23:59:59+00:00" and sc["ended_at"] is None
    assert sc["benchmark_uso"]["last_close"] == uso_close(datetime(2026, 3, 4, 23, tzinfo=timezone.utc))
    assert client.get("/api/trading/briefing?symbol=USO").status_code in (200, 404)
    out = client.post(f"/api/sim/replay/{rid}/stop").json()
    assert out["status"] == "stopped" and out["final"] is True and out["ended_at"] == "2026-03-04T23:59:59+00:00"
    sc = client.get(f"/api/sim/replay/{rid}/score").json()
    assert sc["final"] is True and sc["window"]["ended_at"] == "2026-03-04T23:59:59+00:00"
    assert sc["window"]["end"] == "2026-03-06T23:59:59+00:00"                     # the plan, kept for the tab
    assert sc["notes"] and sc["notes"][0]["account"] == "donald"
    assert client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": "x"}).status_code == 409
    assert client.post("/api/sim/replay/none/step").status_code == 404


# ------------------------------------------------------------------------------------ Donald's PR #20 findings
def _wait_hold(s, loops=200):
    async def go():
        for _ in range(loops):
            await asyncio.sleep(0.05)
            if s.waiting:
                return True
        return False
    return go()


def test_score_while_running_is_to_the_clock_not_the_end(seeded: Database):
    """Finding 1: GET /score on a running replay uses only bars with ts <= clock (benchmark, marks), final=false."""
    bus = FakeBus()
    start, end = T0 + timedelta(days=2), T0 + timedelta(days=5)

    async def go():
        s = await replay.start_replay(seeded, start.isoformat(), end.isoformat(), 600, ["USO"], bus=bus, tick_real_seconds=0.02)
        first = uso_close(start)
        await seeded.add_fill(Fill(order_id="d1", ts=start, symbol="USO", side="buy", qty=100, price=first, commission=0.0,
                                   account="donald"))
        await wait_moving(s)
        await asyncio.sleep(0.3)
        clock = s.clock
        sc = await s.score()
        await s.stop()
        return s, clock, sc, first

    s, clock, sc, first = run(go())
    assert start < clock < end
    assert sc["status"] == "running" and sc["final"] is False and sc["ended_at"] is None
    assert replay.parse_when(sc["window"]["as_of"]) == clock.replace(microsecond=0) or replay.parse_when(sc["window"]["as_of"]) <= clock
    visible = [T0 + timedelta(hours=h) for h in range(DAYS * 24 + 1) if start <= T0 + timedelta(hours=h) <= clock]
    assert sc["window"]["bars"] == len(visible) and sc["window"]["bars"] < sc["window"]["bars_total"]
    last_seen = uso_close(visible[-1])
    bench = sc["benchmark_uso"]
    assert bench["last_close"] == last_seen and bench["bars"] == len(visible) - 1   # (13): the start bar is shown, not bought
    assert bench["last_close"] != uso_close(end)                                        # not the future price
    d = sc["accounts"]["donald"]
    assert d["open_positions"] == {"USO": 100.0}
    assert abs(d["end_equity"] - (100_000.0 - 100 * first + 100 * last_seen)) < 0.01
    assert "so far" in sc["verdict"]


def test_stop_early_marks_at_the_clock_not_the_planned_end(seeded: Database):
    """Finding 2: a replay stopped early records ended_at = clock; window.end stays the plan, window.ended_at the fact."""
    bus = FakeBus()
    start, end = T0 + timedelta(days=1), T0 + timedelta(days=8)

    async def go():
        s = await replay.start_replay(seeded, start.isoformat(), end.isoformat(), 600, ["USO"], bus=bus, tick_real_seconds=0.02)
        first = uso_close(start)
        await seeded.add_fill(Fill(order_id="j1", ts=start, symbol="USO", side="buy", qty=10, price=first, commission=0.0,
                                   account="jeffrey"))
        await wait_moving(s)
        await asyncio.sleep(0.2)
        out = await s.stop("early")
        return s, out, await s.score(), first

    s, out, sc, first = run(go())
    stop_clock = s.clock
    assert start < stop_clock < end
    assert s.ended_at == stop_clock and out["ended_at"] == stop_clock.isoformat() and out["final"] is True
    assert sc["final"] is True and sc["status"] == "stopped"
    assert sc["window"]["end"] == end.isoformat() and sc["window"]["ended_at"] == stop_clock.isoformat()
    assert replay.parse_when(sc["window"]["as_of"]) == stop_clock.replace(microsecond=0)
    seen = [T0 + timedelta(hours=h) for h in range(DAYS * 24 + 1) if start <= T0 + timedelta(hours=h) <= stop_clock]
    last_seen = uso_close(seen[-1])
    assert sc["benchmark_uso"]["last_close"] == last_seen and sc["benchmark_uso"]["last_close"] != uso_close(end - timedelta(hours=1))
    j = sc["accounts"]["jeffrey"]
    assert abs(j["end_equity"] - (100_000.0 - 10 * first + 10 * last_seen)) < 0.01
    # the kv record carries ended_at too, and a session rebuilt from it scores the same way
    rec = run(_kv(seeded, f"sim:replay:{s.id}"))
    assert rec["ended_at"] == stop_clock.isoformat() and rec["final"] is True
    run(_reload_and_compare(seeded, s.id, sc))


async def _reload_and_compare(db, rid, sc):
    replay._sessions.pop(rid, None)
    s2 = await replay.load_from_kv(db, rid)
    assert s2 is not None and s2.ended_at is not None
    sc2 = await s2.score()
    assert sc2["window"]["as_of"] == sc["window"]["as_of"] and sc2["benchmark_uso"]["last_close"] == sc["benchmark_uso"]["last_close"]
    assert sc2["accounts"]["jeffrey"]["end_equity"] == sc["accounts"]["jeffrey"]["end_equity"]


def test_score_is_partitioned_by_replay_and_starts_at_starting_cash(seeded: Database):
    """Finding 3 (engine side): fills of another replay or of practice trading never count; the practice book's
    equity history before the window does not set the start equity (every account opens a fresh $100k book)."""
    bus = FakeBus()
    start, end = T0 + timedelta(days=2), T0 + timedelta(days=4) - timedelta(seconds=1)

    async def go():
        # practice history before the window: donald was rich, and holds 100 USO from "replay 1"
        await seeded.add_equity(start - timedelta(days=1), 150_000.0, 150_000.0, account="donald")
        await seeded.add_fill(Fill(order_id="old", ts=start - timedelta(days=1), symbol="USO", side="buy", qty=100,
                                   price=50.0, commission=0.0, account="donald", replay_id="rp-previous"))
        await seeded.add_fill(Fill(order_id="prac", ts=start - timedelta(hours=1), symbol="USO", side="buy", qty=5,
                                   price=50.0, commission=0.0, account="donald"))             # practice, replay_id NULL
        s = await replay.start_replay(seeded, start.isoformat(), end.isoformat(), 600, ["USO"], bus=bus, tick_real_seconds=0.02)
        last = uso_close(T0 + timedelta(days=3, hours=23))
        # a sale of leftovers in this replay is a short in a fresh book: counted as a sell with nothing held
        await seeded.add_fill(Fill(order_id="d2", ts=start + timedelta(hours=1), symbol="USO", side="sell", qty=100,
                                   price=last, commission=0.0, account="donald"))
        await s.wait(timeout=20)
        return s, await s.score()

    s, sc = run(go())
    d = sc["accounts"]["donald"]
    assert d["start_equity"] == 100_000.0                       # not the 150k practice equity
    assert d["n_trades"] == 1 and d["sells"] == 1 and d["buys"] == 0
    # the stored fills carry the right replay ids: only d2 belongs to this replay
    fills = run(seeded.fills(limit=100, account="donald", replay_id=s.id))
    assert [f.order_id for f in fills] == ["d2"]
    assert all(f.replay_id == s.id for f in fills)
    assert sc["final"] is True and sc["ended_at"] == sc["window"]["end"]


async def seed_daily(db: Database, days: int = 14) -> list[datetime]:
    """Daily bars stamped at the END of their day (23:59:59 UTC, finding 4a), trading days only (no weekends)."""
    bars, stamps = [], []
    for i in range(days):
        day = (T0 + timedelta(days=i)).date()
        if day.weekday() >= 5:
            continue
        ts = replay.end_of_day(day)
        stamps.append(ts)
        px = round(70.0 + 0.5 * i, 2)
        for sym, mult in zip(("USO", "BNO"), (1.0, 0.42)):
            bars.append(PricePoint(symbol=sym, ts=ts, open=px * mult, high=px * mult, low=px * mult,
                                   close=round(px * mult, 2), source="yahoo:1d"))
    await db.add_prices(bars)
    return stamps


def test_step_mode_with_daily_bars_holds_at_end_of_day_and_skips_days_without_a_bar(tmp_path: Path):
    """Finding 4b: with end-of-day daily bars the start hold shows the start day's close; a step lands on the next
    trading day's 23:59:59 and skips the weekend; an order decided at a hold fills at the next day's bar."""
    db = run(Database(tmp_path / "daily.sqlite").connect())
    bus = FakeBus()
    # 2026-03-01 is a Sunday: 03-06 is Friday, 03-07/08 the weekend, 03-09 Monday
    try:
        async def go():
            stamps = await seed_daily(db)
            s = await replay.start_replay(db, "2026-03-05", "2026-03-11", None, ["USO", "BNO"], bus=bus, mode="step",
                                          tick_real_seconds=0.02)
            hold0 = datetime(2026, 3, 5, 23, 59, 59, tzinfo=timezone.utc)
            assert s.clock == hold0 and s.hold_clock == hold0 and s.waiting
            await asyncio.sleep(0.1)
            assert s.bars_published == 2                                             # Thursday's two bars (USO, BNO)
            lp = await db.latest_price("USO")
            assert lp is not None and lp.ts == hold0                                 # the day's close is visible
            await s.note("donald", "Decision: buy")
            st = await s.step()
            assert st["step_target"] == "2026-03-06T23:59:59+00:00"                 # Friday
            assert await _wait_hold(s)
            assert s.clock == datetime(2026, 3, 6, 23, 59, 59, tzinfo=timezone.utc)
            await s.note("donald", "Decision: hold")
            st = await s.step()
            assert st["step_target"] == "2026-03-09T23:59:59+00:00"                 # Monday: the weekend is skipped
            assert await _wait_hold(s)
            assert s.clock == datetime(2026, 3, 9, 23, 59, 59, tzinfo=timezone.utc) and s.steps == 2
            published = [b.ts for b, _ in bus.of("price")]
            assert published == sorted(published) and published[-1] == s.clock
            assert {b.ts.date().isoformat() for b, _ in bus.of("price")} == {"2026-03-05", "2026-03-06", "2026-03-09"}
            assert (await db.latest_price("BNO")).ts == s.clock
            # the 'day' and 'hold_clock' of the status describe the hold
            st = s.status_dict()
            assert st["day"] == "2026-03-09" and st["hold_clock"] == s.clock.isoformat() and st["waiting"] is True
            await s.stop()
            return stamps

        run(go())
    finally:
        run(db.close())


async def _all_orders(db):
    """Every order whatever its replay partition (builder B's ``replay_id=ANY_REPLAY``; else the plain read)."""
    try:
        import tankerwatch.db as dbmod
        return await db.orders(limit=1000, account=None, replay_id=getattr(dbmod, "ANY_REPLAY", "any"))
    except TypeError:
        return await db.orders(limit=1000, account=None)


def test_replay_end_cancels_resting_orders_and_runs_end_hooks(seeded: Database):
    """Finding 10 (engine side): on stop/done every order of this replay still resting is cancelled with the note
    'replay ended'; registered end hooks (the paper broker's) run first; other replays' orders are untouched."""
    from tankerwatch.models import Order
    bus = FakeBus()
    seen: list[str] = []

    async def hook(session):
        seen.append(session.id)

    unregister = replay.register_end_hook(hook)
    try:
        async def go():
            s = await replay.start_replay(seeded, "2026-03-03", "2026-03-05", 600, ["USO"], bus=bus, tick_real_seconds=0.02)
            clock = s.clock
            await seeded.upsert_order(Order(id="rest-1", ts=clock, symbol="USO", side="buy", qty=10, status="submitted",
                                            note="awaiting next replay bar", account="donald"))
            await seeded.upsert_order(Order(id="done-1", ts=clock, symbol="USO", side="buy", qty=10, status="filled",
                                            account="donald"))
            await seeded.upsert_order(Order(id="other", ts=clock, symbol="USO", side="buy", qty=10, status="submitted",
                                            account="donald", replay_id="rp-other"))
            await seeded.upsert_order(Order(id="practice", ts=clock, symbol="USO", side="buy", qty=1, status="submitted",
                                            account="jeffrey", replay_id="__none__"))
            await s.stop("test")
            return s

        s = run(go())
        orders = {o.id: o for o in run(_all_orders(seeded))}
        assert orders["rest-1"].replay_id == s.id and orders["rest-1"].status == "cancelled"
        assert orders["rest-1"].note.endswith("replay ended") and "awaiting next replay bar" in orders["rest-1"].note
        assert orders["done-1"].status == "filled"
        assert orders["other"].status == "submitted" and orders["practice"].status == "submitted"
        assert seen == [s.id]
        cancelled = [o for o, _ in bus.of("order") if getattr(o, "status", "") == "cancelled"]
        assert [o.id for o in cancelled] == ["rest-1"]
    finally:
        unregister()


def test_halt_ends_the_replay_like_a_stop_but_says_why(seeded: Database):
    """Builder B's R4-in-a-replay path calls ``session.halt("zero")``: same end as a stop (status 'stopped', clock
    back, resting orders cancelled) with ``halted: true`` and ``ended_reason`` in the status and the score."""
    async def go():
        s = await replay.start_replay(seeded, "2026-03-03", "2026-03-05", 600, ["USO"], bus=FakeBus(), tick_real_seconds=0.02)
        await wait_moving(s)
        out = await s.halt("zero")
        return s, out, await s.score()

    s, out, sc = run(go())
    assert out["status"] == "stopped" and out["final"] is True and out["halted"] is True
    assert out["ended_reason"] == "halted: zero" and out["ended_at"] == s.clock.isoformat()
    assert sc["halted"] is True and sc["ended_reason"] == "halted: zero" and sc["final"] is True
    assert replay.active() is None and clock_offset() == timedelta(0)
    rec = run(_kv(seeded, f"sim:replay:{s.id}"))
    assert rec["halted"] is True and rec["ended_reason"] == "halted: zero"


def test_session_is_active_before_its_first_publish(seeded: Database, monkeypatch):
    """Verifier (finding 3): ``current_id()`` names the session BEFORE the start-hold analytics publish anything.
    The paper broker, db.py and prices.py key the book, the marks and the ledger rows on ``current_id()``; when the
    start-hold signal was published before the session was registered, the bot reacting to it sold the PRACTICE
    book at the replay's price (seen on the headless boot)."""
    import tankerwatch.analytics.signals as sigmod
    seen: list[tuple] = []

    async def fake_signal(db, now=None):
        seen.append((replay.current_id(), replay.active()))
        return None

    monkeypatch.setattr(sigmod, "compute_signal", fake_signal)
    bus = FakeBus()

    async def go():
        s = await replay.start_replay(seeded, "2026-03-03", "2026-03-05", None, ["USO"], bus=bus, mode="step",
                                      tick_real_seconds=0.02)
        assert s.waiting and replay.current_id() == s.id
        await s.stop("test")
        return s

    s = run(go())
    assert seen and all(rid == s.id and sess is s for rid, sess in seen)
    assert replay.current_id() is None and replay.active() is None


def test_step_hold_pins_the_read_cap_at_the_hold_clock(seeded: Database):
    """Verifier (finding 8, strictly): at every hold (the start included) ``read_cap()`` is pinned at the hold clock,
    so a row stamped a few ms after 23:59:59 by a driver tick is not readable while the clock holds; the pin is
    lifted when the replay steps and when it stops."""
    bus = FakeBus()

    async def go():
        s = await replay.start_replay(seeded, "2026-03-03", "2026-03-05", None, ["USO"], bus=bus, mode="step",
                                      tick_real_seconds=0.02)
        hold0 = datetime(2026, 3, 3, 23, 59, 59, tzinfo=timezone.utc)
        assert s.waiting and s.clock == hold0 and read_cap_pin() == hold0 and read_cap() == hold0
        await asyncio.sleep(0.1)                                   # real time passes; the cap and the app clock do not
        assert read_cap() == hold0 == utcnow()                     # utcnow() holds at the pin too (founders audit BR-6)
        await s.note("donald", "Decision: hold")
        await s.step()
        assert await _wait_hold(s)
        hold1 = datetime(2026, 3, 4, 23, 59, 59, tzinfo=timezone.utc)
        assert s.clock == hold1 and read_cap_pin() == hold1 and read_cap() == hold1
        await s.stop("test")
        assert read_cap_pin() is None and read_cap() > hold1
    run(go())


# ------------------------------------------------------------------------------------ Donald, 06:47 UTC: repeatability
def test_republished_events_are_marked_as_replayed(seeded: Database):
    """Everything the replay re-publishes from stored history (bars, positions, stored signals) carries the
    ``replayed`` marker, so an engine deriving rows from live events (the cargo engine) can skip the store; the
    rows the replay computes itself (region stats, its own signal) are not marked: they are new, stamped with the
    replay id by the db layer."""
    bus = FakeBus()
    start, end = T0 + timedelta(days=3), T0 + timedelta(days=4) - timedelta(seconds=1)

    async def go():
        s = await replay.start_replay(seeded, start.isoformat(), end.isoformat(), 600, ["USO"], bus=bus, tick_real_seconds=0.02)
        await s.wait(timeout=20)
        return s

    s = run(go())
    assert s.status == "done" and s.positions_published > 0 and bus.of("price")
    assert all(replay.is_replayed(b) for b, _ in bus.of("price"))
    assert all(replay.is_replayed(p) for p, _ in bus.of("position"))
    sigs = [d for d, _ in bus.of("signal")]
    assert any(d.name == "supply" for d in sigs)                               # the stored one went out once
    assert all(replay.is_replayed(d) == (d.name == "supply") for d in sigs)    # the replay's own signals are new rows
    assert not any(replay.is_replayed(rows[0]) for rows, _ in bus.of("region_stats"))
    assert not replay.is_replayed(PricePoint(symbol="USO", ts=start, close=1.0, source="x"))   # no replay running now


async def seed_repeatable(db: Database, start_day: datetime, days: int) -> dict[str, int]:
    """A window where the bot trades: end-of-day daily bars (USO, BNO) whose closes move, two vessels reporting
    every six hours with draughts (the cargo engine has work), some historical cargo rows and one stored signal
    inside the window (Donald's (a): the replay re-publishes it). Returns the initial row counts."""
    from tankerwatch.models import CargoEstimate
    bars, positions, cargo_rows = [], [], []
    closes = [70.0, 70.9, 70.2, 71.4, 70.6, 71.9, 71.1, 72.3, 71.6, 72.8]
    for i in range(days):
        day = (start_day + timedelta(days=i)).date()
        if day.weekday() >= 5:
            continue
        ts = replay.end_of_day(day)
        px = closes[i % len(closes)]
        for sym, mult in (("USO", 1.0), ("BNO", 0.42)):
            bars.append(PricePoint(symbol=sym, ts=ts, open=px * mult, high=px * mult, low=px * mult,
                                   close=round(px * mult, 2), source="yahoo:1d"))
    for h in range(0, days * 24, 6):
        ts = start_day + timedelta(hours=h)
        positions.append(Position(mmsi=100, ts=ts, lat=25.0, lon=55.0 + h * 0.01, sog_kn=12.0, draught_m=20.5, source="aisstream"))
        positions.append(Position(mmsi=200, ts=ts, lat=29.0, lon=-94.0 - h * 0.01, sog_kn=0.2, draught_m=8.5, source="aisstream"))
        cargo_rows.append(CargoEstimate(mmsi=100, ts=ts, draught_m=20.5, sog_kn=12.0, laden_fraction=0.9, cargo_tonnes=250_000.0,
                                        cargo_bbl=1_800_000.0, method="draught", confidence=0.8, state="laden"))
    await db.add_prices(bars)
    await db.add_positions(positions)
    await db.add_cargo(cargo_rows)
    await db.add_signal(Signal(ts=start_day + timedelta(hours=12), name="supply", value=0.6, direction="long", strength=0.6))
    return await history_counts(db)


async def history_counts(db: Database) -> dict[str, int]:
    """``COUNT(*)`` of the shared history (``replay_id IS NULL`` where the column exists) and of every row, per
    table the finding names."""
    out: dict[str, int] = {}
    for table in ("signals", "region_stats", "cargo"):
        cols = [c["name"] for c in await db._columns(table)]
        cur = await db.conn.execute(f"SELECT COUNT(*) FROM {table}")
        out[table + "_all"] = int((await cur.fetchone())[0])
        if "replay_id" in cols:
            cur = await db.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE replay_id IS NULL")
            out[table] = int((await cur.fetchone())[0])
        else:
            out[table] = out[table + "_all"]
    return out


def test_two_identical_step_replays_match_and_leave_the_history_unchanged(tmp_path: Path, monkeypatch):
    """Donald's acceptance test (PR #20 thread, 06:47 UTC): "two runs over a window where the bot trades must give
    equal end_equity, and row counts of all three tables must be the same before and after."

    The real setup: the signal bot and the cargo engine on the process bus, a step-mode replay over one trading
    week with a hold-point signal that flips sign every day (so the bot buys, sells, buys, sells; each order rests
    and fills at the next day's bar), a donald note at every hold. Run it twice over the same window:
    * the bot's ``end_equity`` and ``n_trades`` are identical (and it did trade);
    * ``signals``, ``region_stats`` and ``cargo`` have the same number of history rows (``replay_id IS NULL``)
      before run 1, after run 1 and after run 2: what the replay computed at its holds is stamped with its id
      (builder A's db layer), what it re-published (positions) made the cargo engine store nothing at all;
    * outside a replay the capped reads show none of the replay's rows (the next run cannot re-publish them).
    """
    from tankerwatch.analytics import signals as sigmod
    from tankerwatch.analytics.cargo import CargoEngine
    from tankerwatch.bus import bus as process_bus
    from tankerwatch.config import Settings
    from tankerwatch.trading import bot as bot_mod

    start_day = datetime(2026, 3, 2, tzinfo=timezone.utc)                     # a Monday
    flips: list[tuple[datetime, str]] = []

    async def fake_signal(db, now=None):
        """Stands in for the composite: long on even days of the window, short on odd ones; stored and published
        exactly like the real one (so a run that leaked its rows into history would be re-published by the next)."""
        ts = now or utcnow()
        long = (ts.date() - start_day.date()).days % 2 == 0
        sig = Signal(ts=ts, name="oil_supply_composite", value=0.9 if long else -0.9, zscore=0.9 if long else -0.9,
                     direction="long" if long else "short", strength=0.8, explanation="test: flips daily")
        await db.add_signal(sig)
        await process_bus.publish("signal", sig)
        flips.append((ts, sig.direction))
        return sig

    async def ready(db, symbol):
        return {"ready": True, "blockers": [], "sources": {}, "simulated": True, "summary": "test briefing",
                "symbol": symbol, "implementation": "test"}

    monkeypatch.setattr(sigmod, "compute_signal", fake_signal)
    monkeypatch.setattr(bot_mod, "build_briefing", ready)
    cfg = Settings(path=tmp_path / "config.yaml")
    cfg.data["app"]["data_dir"] = str(tmp_path / "data")
    cfg.data["trading"].update({"broker": "paper", "instrument": "USO", "starting_cash": 100_000.0, "max_gross_pct": 1.0,
                                "max_notional_pct": 1.0, "daily_loss_limit_pct": 0.05, "max_drawdown_pct": 0.10,
                                "live_enabled": False, "live_ack": ""})

    async def play(db, engine, run_no: int) -> dict:
        s = await replay.start_replay(db, "2026-03-02", "2026-03-06", None, ["USO", "BNO"], mode="step", tick_real_seconds=0.02)
        holds = 0
        while s.running:
            assert s.waiting, s.status_dict()
            holds += 1
            # finding 11 in BOTH runs: the region row this replay computed at the hold is visible to it (a key
            # without the partition dropped run 2's rows at the instants run 1 already used; hence replay_key in the key)
            regions = await db.region_stats(region="GLOBAL")
            assert regions and regions[-1].ts == s.clock, \
                (f"run {run_no}, hold {holds} at {s.clock.isoformat()}: this replay's own region row is not visible "
                 f"(replay {s.id}); newest visible: {[r.ts.isoformat() for r in regions][-3:]}")
            await s.note("donald", f"Decision: step {holds} at {s.clock.date().isoformat()}")
            await s.step()
            for _ in range(600):
                await asyncio.sleep(0.05)
                if not s.running or s.waiting:
                    break
            else:
                raise AssertionError("a step did not finish")
        assert s.status == "done" and s.ended_at == s.end and holds == 4          # Mon hold .. Thu hold; Fri ends it
        assert s.positions_published > 0 and s.bars_published == 10
        sc = await s.score()
        return {"id": s.id, "bot": sc["accounts"]["bot"], "counts": await history_counts(db),
                "replayed": engine.replayed, "stored": engine.stored, "flushed": engine.flushed}

    async def go():
        db = await Database(tmp_path / "repeat.sqlite").connect()
        engine = CargoEngine(db=db, flush_interval=0.05)
        engine.subscribe()
        tb = bot_mod.TradingBot(db, cfg)
        try:
            before = await seed_repeatable(db, start_day, 5)
            await tb.start()
            assert tb.running
            one = await play(db, engine, 1)
            two = await play(db, engine, 2)
            await engine.stop()
            rescored = (await replay.get(one["id"]).score())["accounts"]["bot"]     # run 1, scored after run 2
            after_fills = await db.fills(limit=1000, account="bot", replay_id=one["id"])
            visible_signals = await db.signals()
            visible_regions = await db.region_stats(region="GLOBAL")
            return before, one, two, rescored, after_fills, visible_signals, visible_regions
        finally:
            await tb.stop()
            engine.unsubscribe()
            await db.close()

    before, one, two, rescored, fills1, visible_signals, visible_regions = run(go())
    assert one["id"] != two["id"]
    # the bot traded, and every hold flipped the signal
    assert one["bot"]["n_trades"] >= 2 and one["bot"]["buys"] >= 1 and one["bot"]["sells"] >= 1
    assert [d for _, d in flips][:4] == ["long", "short", "long", "short"]
    assert [f.side for f in fills1] == ["buy", "sell", "buy", "sell"] and all(f.replay_id == one["id"] for f in fills1)
    assert one["bot"]["end_equity"] != 100_000.0                                 # a real result, not an untouched book
    # Donald's criterion: run 2 equals run 1
    assert two["bot"]["end_equity"] == one["bot"]["end_equity"], (one["bot"], two["bot"])
    assert two["bot"]["n_trades"] == one["bot"]["n_trades"] and two["bot"]["return_pct"] == one["bot"]["return_pct"]
    assert two["bot"]["cash"] == one["bot"]["cash"] and two["bot"]["open_positions"] == one["bot"]["open_positions"]
    # the shared history is untouched by either run (NULL replay_id rows), though the replays did compute rows
    for table in ("signals", "region_stats", "cargo"):
        assert before[table] == one["counts"][table] == two["counts"][table], (table, before, one["counts"], two["counts"])
    assert one["counts"]["signals_all"] > before["signals_all"] and two["counts"]["signals_all"] > one["counts"]["signals_all"]
    assert one["counts"]["region_stats_all"] > before["region_stats_all"]
    # (c): re-published positions were estimated (and published) but no cargo row was stored, tagged or not
    assert before["cargo_all"] == one["counts"]["cargo_all"] == two["counts"]["cargo_all"], (before, one["counts"], two["counts"])
    assert two["stored"] == 0 and two["flushed"] == 0
    assert one["replayed"] > 0 and two["replayed"] > one["replayed"]
    # outside a replay the capped reads see history only: the seeded signal, none of the replays' hold signals
    assert [x.name for x in visible_signals] == ["supply"]
    assert visible_regions == []
    # item 5: nothing is deleted or overwritten at replay end; run 1's rows are still its own after run 2
    assert rescored["end_equity"] == one["bot"]["end_equity"] and rescored["n_trades"] == one["bot"]["n_trades"]
    assert rescored["equity_points"] == one["bot"]["equity_points"] and rescored["max_drawdown_pct"] == one["bot"]["max_drawdown_pct"]
