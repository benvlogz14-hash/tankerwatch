"""Founders audit, dimension blind-replay-leaks (BR-1 .. BR-6): one clock owner, no reader past the replay clock.

BR-1 concurrent starts leave exactly one running replay and a stop stops every running session;
BR-2 connector start/stop is refused (409) under a replay and a (re)started simulator stands still while it does
      not own the clock; BR-3 the practice report never hands back the present or a future USO bar; BR-4 the
      Terminal's log ring is capped at the replay clock; BR-5 the Markets read bound is exact under a replay whose
      clock runs ahead of wall time; BR-6 the API leak check probes the HTTP routes, the status counts and
      connector stamps are capped, and the replay status hides how far the history extends while it runs.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-replay-leaks-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "1")

import pytest  # noqa: E402

from tankerwatch import leakcheck, replay  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import (Position, PricePoint, clock_offset, read_cap, realnow, set_clock_offset,  # noqa: E402
                                set_read_cap_pin, utcnow)
from tankerwatch.scheduler import SIMULATOR, make_log_entry  # noqa: E402

T0 = datetime(2026, 3, 1, tzinfo=timezone.utc)
DAYS = 10
SYMBOLS = ("USO", "BNO", "CL=F", "BZ=F")


def run(coro):
    return asyncio.run(coro)


class _Replay:
    """Stands in for a running ReplaySession so ``replay.active()`` answers while the clock is set elsewhere."""
    status = "running"

    def __init__(self, rid: str) -> None:
        self.id = rid


class FakeBus:
    def __init__(self):
        self.events = []

    async def publish(self, topic, data):
        self.events.append((topic, data))


@pytest.fixture(autouse=True)
def _clean_clock(monkeypatch):
    set_clock_offset(None)
    set_read_cap_pin(None)
    monkeypatch.setattr(replay, "_active", None)
    monkeypatch.setattr(replay, "_starting", None)
    monkeypatch.setattr(replay, "_sessions", {})
    monkeypatch.setitem(settings.data.setdefault("trading", {}), "live_enabled", False)
    yield
    set_clock_offset(None)
    set_read_cap_pin(None)


def hourly_bars(start: datetime, days: int, source: str = "yahoo:1h") -> list[PricePoint]:
    bars = []
    for h in range(days * 24 + 1):
        ts = start + timedelta(hours=h)
        base = 70.0 + 0.05 * h
        for sym, mult in zip(SYMBOLS, (1.0, 0.42, 0.9, 0.95)):
            bars.append(PricePoint(symbol=sym, ts=ts, open=base * mult, high=base * mult, low=base * mult,
                                   close=round(base * mult, 2), source=source))
    return bars


async def seed(db: Database) -> None:
    await db.add_prices(hourly_bars(T0, DAYS))
    await db.add_positions([Position(mmsi=100, ts=T0 + timedelta(hours=h), lat=25.0, lon=55.0 + h * 0.01, sog_kn=12.0,
                                     draught_m=20.0, source="aisstream") for h in range(0, DAYS * 24, 6)])


@pytest.fixture()
def seeded(tmp_path: Path):
    db = run(Database(tmp_path / "leaks.sqlite").connect())
    run(seed(db))
    yield db
    run(asyncio.wait_for(db.close(), 10))


@pytest.fixture()
def client(tmp_path: Path):
    """App client (simulation mode, scheduler disabled: connector objects exist but never start)."""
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


# ------------------------------------------------------------------------------------ BR-1: one clock owner
def test_concurrent_starts_leave_exactly_one_running_replay(seeded: Database):
    """Three POST /api/sim/replay at once: one starts, two are refused 409, one session owns the clock."""
    bus = FakeBus()
    end = (T0 + timedelta(days=8)).date().isoformat()

    async def go():
        starts = [replay.start_replay(seeded, (T0 + timedelta(days=d)).date().isoformat(), end, None, ["USO"], bus=bus,
                                      mode="step", tick_real_seconds=0.02) for d in (2, 3, 4)]
        results = await asyncio.gather(*starts, return_exceptions=True)
        sessions = [r for r in results if isinstance(r, replay.ReplaySession)]
        refused = [r for r in results if isinstance(r, replay.ReplayRefused)]
        assert len(sessions) == 1 and len(refused) == 2, results
        s = sessions[0]
        assert all(s.id in str(e) and "already running" in str(e) for e in refused)
        assert replay.active() is s and replay.running_sessions() == [s] and replay.current_id() == s.id
        # the clock is this session's hold and nobody else's
        assert s.waiting and utcnow() == s.clock == read_cap()
        assert await replay.stop_active() is True
        assert replay.active() is None and replay.running_sessions() == [] and replay._starting is None
    run(go())


def test_start_session_refuses_a_second_clock_owner_after_prepare(seeded: Database):
    """The guard is re-checked after ``prepare()`` yielded to the loop: a session started directly cannot take over."""
    bus = FakeBus()

    async def go():
        s1 = await replay.start_replay(seeded, "2026-03-03", "2026-03-06", None, ["USO"], bus=bus, mode="step",
                                       tick_real_seconds=0.02)
        s2 = replay.ReplaySession(seeded, "2026-03-04", "2026-03-06", None, ["USO"], bus=bus, mode="step",
                                  tick_real_seconds=0.02)
        with pytest.raises(replay.ReplayRefused):
            await s2.start_session()
        assert s2.status != "running" and replay.active() is s1 and utcnow() == s1.clock
        await s1.stop()
    run(go())


def test_stop_active_stops_every_running_session_not_only_the_registered_one(seeded: Database):
    bus = FakeBus()

    async def go():
        s1 = await replay.start_replay(seeded, "2026-03-03", "2026-03-06", None, ["USO"], bus=bus, mode="step",
                                       tick_real_seconds=0.02)
        # what concurrent starts produced before BR-1: a running session nobody can reach through active()
        orphan = replay.ReplaySession(seeded, "2026-03-04", "2026-03-06", None, ["USO"], bus=bus, mode="step")
        await orphan.prepare()
        orphan.status = "running"
        replay._sessions[orphan.id] = orphan
        assert {x.id for x in replay.running_sessions()} == {s1.id, orphan.id}
        assert await replay.stop_active() is True
        assert replay.running_sessions() == [] and s1.status == "stopped" and orphan.status == "stopped"
        assert clock_offset() == timedelta(0)
    run(go())


def test_start_failure_clears_the_starting_marker(seeded: Database):
    async def go():
        with pytest.raises(replay.ReplayUncovered):
            await replay.start_replay(seeded, "2020-01-01", "2020-01-05", None, ["USO"], bus=FakeBus())
        assert replay._starting is None and replay.active() is None
        s = await replay.start_replay(seeded, "2026-03-03", "2026-03-05", None, ["USO"], bus=FakeBus(), mode="step",
                                      tick_real_seconds=0.02)
        await s.stop()
    run(go())


# ------------------------------------------------------------------------------------ BR-2: connectors under a replay
def test_connector_start_and_stop_are_refused_while_a_replay_runs(client, monkeypatch):
    monkeypatch.setattr(replay, "_active", _Replay("rp-conn"))
    for action in ("start", "stop"):
        r = client.post(f"/api/connectors/{SIMULATOR}/{action}")
        assert r.status_code == 409 and "replay" in r.json()["detail"], r.text
    assert client.post("/api/connectors/no-such-connector/start").status_code == 404
    monkeypatch.setattr(replay, "_active", None)
    assert client.post(f"/api/connectors/{SIMULATOR}/stop").status_code == 200     # harmless: never started


def test_simulator_run_stands_still_while_a_replay_owns_the_clock(monkeypatch):
    from tankerwatch.ingest import simulator as sim_mod
    conn = sim_mod.SimulatorConnector(fleet_size=10, aircraft=2, seed=1)
    calls: list[str] = []

    class _DB:
        async def get_kv(self, key, default=None):
            return None

    async def fake_get_db():
        return _DB()

    async def no_backfill(db):
        return False

    async def statics():
        calls.append("statics")

    async def sweep(positions, statics_):
        calls.append("sweep")

    async def aircraft(*a, **k):
        calls.append("aircraft")
        return []

    async def no_loop(db):
        return None

    monkeypatch.setattr(sim_mod, "get_db", fake_get_db)
    for name, fn in (("ensure_backfilled", no_backfill), ("emit_all_statics", statics), ("_persist_and_publish", sweep),
                     ("emit_aircraft", aircraft), ("_loop", no_loop)):
        monkeypatch.setattr(conn, name, fn)
    replay_offset = timedelta(days=-20)
    set_clock_offset(replay_offset)
    conn.release_clock()                                   # the replay took the clock
    run(conn.run())
    # nothing swept or published, the replay's offset untouched, and the final reset skipped
    assert calls == [] and clock_offset() == replay_offset
    assert "replay owns the clock" in conn.status.detail
    conn.reclaim_clock(resume=False)
    run(conn.run())
    assert calls == ["statics", "sweep", "aircraft"] and clock_offset() == timedelta(0)


# ------------------------------------------------------------------------------------ BR-3: practice report
def test_practice_report_hides_the_present_during_a_replay(tmp_path: Path, monkeypatch):
    from tankerwatch.trading import bot as bot_mod
    db = run(Database(tmp_path / "practice.sqlite").connect())
    try:
        now = realnow().replace(microsecond=0)
        run(db.add_prices([PricePoint(symbol="USO", ts=now - timedelta(days=d), close=60.0 + d, source="yahoo:1d")
                           for d in (1, 2, 3, 15, 16, 17)]))
        started = now - timedelta(days=3)
        run(db.set_kv(bot_mod.PRACTICE_STARTED_KEY, started.isoformat()))
        run(db.set_kv("practice:real_days", "3"))
        # a replay holding ten days ago: the practice start and the benchmark's first bar are in the trader's future
        clock = now - timedelta(days=10)
        set_clock_offset(clock - realnow())
        monkeypatch.setattr(replay, "_active", _Replay("rp-practice"))
        rep = run(bot_mod.practice_report(db, settings, None))
        assert rep["started_at"] is None and rep["days_elapsed"] == 0.0
        assert rep["buy_and_hold_uso_return_pct"] is None and rep["bot_return_pct"] is None and rep["beats_benchmark"] is None
        assert rep["verdict"] == "unavailable" and rep["replay_id"] == "rp-practice" and "replay" in rep["message"]
        assert rep["real_days"] == 3
        # the clock set back without a registered replay (the CLI leak check): still nothing from after the clock
        monkeypatch.setattr(replay, "_active", None)
        rep = run(bot_mod.practice_report(db, settings, None))
        assert rep["started_at"] is None and rep["buy_and_hold_uso_return_pct"] is None and rep["verdict"] == "unavailable"
        # on the wall clock the protocol reads as before: first real bar at/after the start, last bar at/before now
        set_clock_offset(None)
        rep = run(bot_mod.practice_report(db, settings, None))
        assert rep["started_at"] == started.isoformat() and rep["verdict"] == "health-check"
        assert rep["buy_and_hold_uso_return_pct"] == round((61.0 / 63.0 - 1.0) * 100.0, 3)
    finally:
        run(db.close())


# ------------------------------------------------------------------------------------ BR-4: the Terminal's log ring
def test_logs_are_capped_at_the_replay_clock(client, monkeypatch):
    sched = client.app.state.scheduler
    now = realnow()
    sched._push(make_log_entry("paper fill [bot] buy 218 USO @ 76.4600 (comm 0.00)", "info", "paper", ts=now))
    sched._push(make_log_entry("bot signal long -> target +100 USO @ 66.80", "info", "bot", ts=now - timedelta(days=20)))
    sched._push({"level": "info", "source": "x", "msg": "unstamped line"})    # no ts at all
    sched.logs[-1].pop("ts", None)

    def msgs():
        return [e["msg"] for e in client.get("/api/logs?limit=500").json()]

    served = msgs()
    assert any("76.4600" in m for m in served) and any("66.80" in m for m in served)
    clock = now - timedelta(days=10)
    set_clock_offset(clock - realnow())
    monkeypatch.setattr(replay, "_active", _Replay("rp-logs"))
    try:
        served = msgs()
        assert any("66.80" in m for m in served)
        assert not any("76.46" in m for m in served) and "unstamped line" not in served
        assert all(datetime.fromisoformat(e["ts"]) <= clock + timedelta(seconds=5) for e in client.get("/api/logs").json())
    finally:
        set_clock_offset(None)
    assert any("76.4600" in m for m in msgs())
    # the scheduler method itself: the cap is an argument, no replay needed
    assert len(sched.log_lines(upto=now - timedelta(days=1))) == len([e for e in sched.logs if e.get("ts") and datetime.fromisoformat(e["ts"]) <= now - timedelta(days=1)])


# ------------------------------------------------------------------------------------ BR-5: the Markets read bound
def test_markets_upto_is_exact_under_a_replay_whose_clock_is_ahead_of_wall_time(monkeypatch):
    from tankerwatch.analytics import markets as mk
    set_clock_offset(timedelta(hours=13))              # a rehearsal on simulated data: the clock runs ahead of wall time
    assert mk._upto() > utcnow() + timedelta(minutes=4)            # no replay: five minutes of feed slack
    monkeypatch.setattr(replay, "_active", _Replay("rp-markets"))
    assert mk._upto() <= utcnow()                                  # a replay: exactly the clock, whatever the offset's sign
    hold = utcnow() - timedelta(minutes=30)
    set_read_cap_pin(hold)
    assert mk._upto() == hold == read_cap() == utcnow()            # at a hold the bound is the pinned hold itself
    set_read_cap_pin(None)
    monkeypatch.setattr(replay, "_active", None)
    set_clock_offset(timedelta(hours=-13))
    assert mk._upto() <= utcnow()                                  # the clock behind wall time: exact, as before


def test_utcnow_holds_at_a_pinned_hold():
    hold = realnow() - timedelta(days=3)
    set_clock_offset(hold - realnow() - timedelta(seconds=30))     # the offset clock sits 30 s before the hold ...
    set_read_cap_pin(hold)
    assert utcnow() < hold and read_cap() < hold                  # ... the pin never moves a clock forward
    set_clock_offset(hold - realnow() + timedelta(seconds=30))     # ... and 30 s after it
    assert utcnow() == hold == read_cap()                          # the clock holds at the hold
    set_read_cap_pin(None)
    assert utcnow() > hold


# ------------------------------------------------------------------------------------ BR-6: status, connectors, leak check
def test_status_counts_and_connector_stamps_are_capped_during_a_replay(client, monkeypatch):
    db = client.portal_db
    now = realnow()
    client.portal.call(db.add_prices, [PricePoint(symbol="USO", ts=now + timedelta(hours=h), close=60.0, source="yahoo:1d")
                                       for h in (-24 * 20, -24 * 15, -24 * 5, -24, 1, 20)])
    sim = client.app.state.scheduler.connectors[SIMULATOR]
    sim.status.last_message_at = now + timedelta(hours=12)         # the simulated present
    body = client.get("/api/status").json()
    assert body["counts"]["prices"] == 6                           # no replay: the table size, as before
    # a replay in the past: counts and stamps stop at the replay clock
    clock = now - timedelta(days=10)
    set_clock_offset(clock - realnow())
    monkeypatch.setattr(replay, "_active", _Replay("rp-status"))
    try:
        body = client.get("/api/status").json()
        assert body["counts"]["prices"] == 2
        st = next(c for c in body["connectors"] if c["name"] == SIMULATOR)
        assert datetime.fromisoformat(st["last_message_at"]) <= clock + timedelta(seconds=5)
        st = next(c for c in client.get("/api/connectors").json()["connectors"] if c["name"] == SIMULATOR)
        assert datetime.fromisoformat(st["last_message_at"]) <= clock + timedelta(seconds=5)
        # a replay whose clock runs AHEAD of wall time (sim-data rehearsal): still capped at its clock, not at +5 min
        set_clock_offset(timedelta(hours=13))
        assert client.get("/api/status").json()["counts"]["prices"] == 5
    finally:
        set_clock_offset(None)
    monkeypatch.setattr(replay, "_active", None)
    st = next(c for c in client.get("/api/status").json()["connectors"] if c["name"] == SIMULATOR)
    assert datetime.fromisoformat(st["last_message_at"]) == now + timedelta(hours=12)


def test_api_leakcheck_probes_every_http_route_and_the_status_hides_the_history_end(client, monkeypatch):
    db = client.portal_db
    now = realnow()
    start_hist = (now - timedelta(days=20)).replace(minute=0, second=0, microsecond=0)
    client.portal.call(db.add_prices, hourly_bars(start_hist, 19))
    client.portal.call(db.set_kv, "practice:started_at", now.isoformat())     # practice "started" in the present
    day = (now - timedelta(days=10)).date().isoformat()
    r = client.post("/api/sim/replay", json={"start": day, "end": (now - timedelta(days=5)).date().isoformat(),
                                             "mode": "step", "symbols": list(SYMBOLS)})
    assert r.status_code == 200, r.text
    rid = r.json()["replay_id"]
    assert r.json()["history"]["latest"] is None and r.json()["history"]["earliest"] is not None
    st = client.get(f"/api/sim/replay/{rid}").json()
    assert st["waiting"] is True and st["history"]["latest"] is None
    # the whole app agrees on the hold clock: "as of" stamps are the hold itself, never a few ms past it
    assert client.get("/api/status").json()["ts"] == st["clock"]
    # a second start while this one holds is refused
    r2 = client.post("/api/sim/replay", json={"start": day, "end": (now - timedelta(days=5)).date().isoformat(), "mode": "step"})
    assert r2.status_code == 409 and rid in r2.json()["detail"]
    # the practice report hides the present
    pr = client.get("/api/trading/practice").json()
    assert pr["started_at"] is None and pr["buy_and_hold_uso_return_pct"] is None and pr["verdict"] == "unavailable"

    report = client.get(f"/api/sim/replay/{rid}/leakcheck").json()
    names = {c["name"] for c in report["checks"]}
    assert {f"http.{n}" for n, _ in leakcheck.HTTP_ROUTES} <= names, sorted(names)
    http = [c for c in report["checks"] if c["name"].startswith("http.")]
    assert all(c.get("http_status") == 200 for c in http), [(c["name"], c.get("http_status")) for c in http]
    assert report["in_force"] is True and report["ok"] is True and report["leaks"] == 0 and report["errors"] == 0, \
        [c for c in report["checks"] if c["status"] not in ("ok", "info")]
    assert {c["name"] for c in http if c["kind"] == "info"} == {f"http.{n}" for n in leakcheck.HTTP_INFO_ROUTES}

    # POST /api/sim/replay/stop stops every running session, an orphan included
    orphan = replay.ReplaySession(db, day, (now - timedelta(days=5)).date().isoformat(), None, ["USO"], mode="step")
    client.portal.call(orphan.prepare)
    orphan.status = "running"
    replay._sessions[orphan.id] = orphan
    r = client.post("/api/sim/replay/stop")
    assert r.status_code == 200 and r.json()["status"] == "stopped"
    assert orphan.status == "stopped" and replay.running_sessions() == [] and replay.active() is None
    assert client.post("/api/sim/replay/stop").status_code == 404
    st = client.get(f"/api/sim/replay/{rid}").json()
    assert st["status"] == "stopped" and st["history"]["latest"] is not None      # history end visible once over
    assert client.get("/api/trading/practice").json()["started_at"] == now.isoformat()
