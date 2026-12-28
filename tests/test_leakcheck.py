"""Leak check (docs/REPLAY-PROTOCOL.md step 3): nothing later than the replay clock may be visible anywhere.

Seeds rows before AND after a chosen clock in every table, sets the process clock to it and expects the probes
(which go through the screens' own reads) to find nothing later than the clock while the raw cross-check counts
the hidden rows. Then bypasses one capped read and expects the corresponding check to leak. No network.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-leak-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))
os.environ.setdefault("TW_APP__NO_SCHEDULER", "1")

import pytest  # noqa: E402

from tankerwatch import leakcheck, replay, replay_cli  # noqa: E402
import sqlite3  # noqa: E402
from tankerwatch.analytics import compare  # noqa: E402
from tankerwatch.analytics.signals import GLOBAL_REGION, SIGNAL_NAME  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.ingest import news  # noqa: E402
from tankerwatch.models import (Aircraft, CargoEstimate, Position, PricePoint, RegionStats, Signal,  # noqa: E402
                                VesselStatic, realnow, set_clock_offset)

UTC = timezone.utc
#: The replay clock: five days ago at noon, so news rows after it fall inside the reader's 48 real hours.
CLOCK = (realnow() - timedelta(days=5)).replace(hour=12, minute=0, second=0, microsecond=0)
START = CLOCK - timedelta(days=6)          # history from here ...
STOP = CLOCK + timedelta(days=4)           # ... to here: rows after CLOCK must stay hidden
SYMBOLS = ("USO", "BNO", "CL=F", "BZ=F")
TABLES = ("positions", "cargo", "prices", "signals", "region_stats", "news", "aircraft")
REPLAY_TABLES = ("signals", "region_stats", "cargo")
OLD_REPLAY = "rp-old"   # an earlier replay whose rows sit in the history tables (Donald's PR #20 thread)


class _Replay:
    """Stands in for a running ReplaySession so ``replay.current_id()`` answers ``id`` while rows are written."""
    status = "running"

    def __init__(self, rid: str) -> None:
        self.id = rid
#: The process clock moves on while the check runs (the offset is set once); a stamp made by the app itself
#: (the briefing's capped "news:checked") may be a few ms past CLOCK and is still legitimately visible.
DRIFT = timedelta(seconds=5)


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


def hours(step: int):
    t = START
    while t <= STOP:
        yield t
        t += timedelta(hours=step)


async def seed(db: Database) -> None:
    """Rows on both sides of CLOCK in every table the screens read."""
    bars = []
    for i, ts in enumerate(hours(1)):
        base = 70.0 + 0.01 * i
        for sym, mult in zip(SYMBOLS, (1.0, 0.42, 0.9, 0.95)):
            bars.append(PricePoint(symbol=sym, ts=ts, open=base * mult, high=base * mult, low=base * mult,
                                   close=round(base * mult, 2), source="yahoo:1h"))
    await db.add_prices(bars)
    await db.upsert_vessels([VesselStatic(mmsi=100, name="A", ship_type=80, dwt_t=300000, vessel_class="VLCC"),
                             VesselStatic(mmsi=200, name="B", ship_type=80, dwt_t=150000, vessel_class="SUEZMAX")])
    await db.add_positions([Position(mmsi=m, ts=ts, lat=25.0, lon=55.0 + i * 0.01, sog_kn=12.0, draught_m=20.0, source="aisstream")
                            for i, ts in enumerate(hours(3)) for m in (100, 200)])
    await db.add_cargo([CargoEstimate(mmsi=m, ts=ts, cargo_bbl=1e6, confidence=0.5, state="laden")
                        for ts in hours(6) for m in (100, 200)])
    for ts in hours(12):
        await db.add_signal(Signal(ts=ts, name=SIGNAL_NAME, value=0.3, direction="long", strength=0.5,
                                   components={"supply": {"status": "ok", "contribution": 0.3}}))
    await db.add_region_stats([RegionStats(region=GLOBAL_REGION, ts=ts, vessels=2, laden_vessels=2, laden_bbl=2e6,
                                           floating_storage_bbl=1e5, loadings_bbl_per_day=1e5, avg_laden_speed_kn=12.0)
                               for ts in hours(3)])
    await db.upsert_aircraft([Aircraft(icao24=f"ac{i:04x}", ts=ts, lat=50.0, lon=0.0, on_ground=False, source="opensky")
                              for i, ts in enumerate(hours(12))])
    for ts in hours(6):
        await db.record_aircraft_count(ts, 10)
    await news.ensure_table(db)
    for i, ts in enumerate(hours(6)):
        await db.conn.execute("INSERT OR IGNORE INTO news VALUES (?,?,?,?,?,?)",
                              (f"https://example.test/{i}", ts.isoformat(timespec="seconds"), f"Oil story {i}", "feed", "supply", 1))
    await db.conn.commit()
    await db.set_kv("news:checked", realnow().isoformat(timespec="seconds"))
    # what an earlier replay left behind, on both sides of CLOCK: stamped with its id, so invisible to everyone else
    prior = replay._active
    replay._active = _Replay(OLD_REPLAY)
    try:
        for ts in hours(12):
            t = ts + timedelta(minutes=7)
            await db.add_signal(Signal(ts=t, name=SIGNAL_NAME, value=-0.9, direction="short", strength=0.9,
                                       components={"supply": {"status": "ok", "contribution": -0.9}}))
            await db.add_region_stats([RegionStats(region=GLOBAL_REGION, ts=t, vessels=99, laden_vessels=99, laden_bbl=9e6,
                                                   floating_storage_bbl=9e5, loadings_bbl_per_day=9e5, avg_laden_speed_kn=9.0)])
            await db.add_cargo([CargoEstimate(mmsi=m, ts=t, cargo_bbl=9e6, confidence=0.9, state="laden") for m in (100, 200)])
    finally:
        replay._active = prior


def write_runs(data_dir: Path, *window_ends: datetime) -> Path:
    folder = data_dir / "research"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "runs.jsonl"
    with open(path, "w", encoding="utf-8") as fh:
        for i, end in enumerate(window_ends):
            rec = {"run_id": f"r{i}", "ts": realnow().isoformat(timespec="seconds"), "scenario": {"id": "sim", "kind": "sim"},
                   "params": {}, "metrics": {"return_pct": 1.0},
                   "window": {"start": (end - timedelta(days=120)).date().isoformat(), "end": end.date().isoformat(), "days": 120}}
            fh.write(json.dumps(rec) + "\n")
    return path


@pytest.fixture()
def seeded(tmp_path: Path):
    db = run(Database(tmp_path / "leak.sqlite").connect())
    run(seed(db))
    write_runs(tmp_path, CLOCK - timedelta(days=1))
    yield db
    run(db.close())


def by_name(report: dict) -> dict[str, dict]:
    return {c["name"]: c for c in report["checks"]}


def leaking(report: dict) -> set[str]:
    return {c["name"] for c in report["checks"] if c["status"] == "leak"}


async def compare_buckets_after(db: Database) -> int:
    """What the Compare screen's own read hands back after the clock (its day spans end at midnight, not the clock)."""
    series = await compare.load_metrics(db, list(compare.METRICS), compare._since(60))
    n = 0
    for s in series.values():
        for day, by_minute in s.items():
            d = datetime.fromisoformat(day).replace(tzinfo=UTC)
            n += sum(1 for m in by_minute if d + timedelta(minutes=m) > CLOCK)
    return n


# ------------------------------------------------------------------------------------ the check at the clock
@pytest.mark.parametrize("mode", ["simulation", "live"])
def test_capped_reads_hold_nothing_after_the_clock(seeded: Database, tmp_path: Path, monkeypatch, mode):
    monkeypatch.setitem(settings.data, "data_mode", mode)
    set_clock_offset(CLOCK - realnow())
    report = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))
    checks = by_name(report)
    assert report["clock"] == CLOCK.isoformat() and report["in_force"] is True and "clock.in_force" not in checks
    assert report["errors"] == 0, [c for c in report["checks"] if c["status"] == "error"]

    # the raw cross-check: every table has rows after the clock that the capped reads hide
    for t in TABLES:
        assert checks[f"cap.{t}"]["hidden_by_cap"] > 0, t
        assert checks[f"cap.{t}"]["ok"] is True
    # the earlier replay's rows are counted per table and none came back from the capped reads
    hidden = checks["history.replay_rows_hidden"]
    assert hidden["kind"] == "read" and hidden["ok"] is True and hidden["count_after_clock"] == 0
    assert hidden["current_replay"] is None and set(hidden["hidden_replay_rows"]) == set(REPLAY_TABLES)
    assert all(hidden["hidden_replay_rows"][t] > 0 for t in REPLAY_TABLES), hidden
    assert all(hidden["leaked_replay_rows"][t] == 0 for t in REPLAY_TABLES), hidden
    # ... and the readers behind the screens saw the history's values, never the old replay's
    sig = run(seeded.signals(limit=1))[0]
    assert sig.value == 0.3 and (run(seeded.region_stats(limit=1)))[0].vessels == 2
    assert all(c.cargo_bbl == 1e6 for c in (run(seeded.latest_cargo())).values())

    # every screen read went through and found something at or before the clock, nothing after it
    expected = {"ships.latest_positions", "ships.track", "ships.cargo", "markets.latest_price", "markets.daily_closes",
                "markets.screen.quotes", "markets.screen.price_range", "markets.screen.daily_closes", "signals.latest",
                "signals.region_stats", "signals.compare_days", "news.recent", "briefing", "research.runs",
                "aircraft.latest", "aircraft.count_history"}
    assert expected <= set(checks)
    for name in expected - {"signals.compare_days"}:
        c = checks[name]
        assert c["kind"] == "read" and c["ok"] is True and c["count_after_clock"] == 0, c
        assert c["newest_ts"] is not None and datetime.fromisoformat(c["newest_ts"]) <= CLOCK + DRIFT, c
    assert checks["news.recent"]["stories"] > 0                 # the 48 h before the clock are shown ...
    assert "not shown" not in checks["news.recent"]["detail"]   # ... all of them
    assert checks["briefing"]["sources"]["instrument_price"] is not None
    assert checks["ships.statics"]["kind"] == "info" and checks["research.summary"]["kind"] == "info"

    # The Compare screen's own read spans whole days: the check reports exactly what that read returns.
    after = run(compare_buckets_after(seeded))
    c = checks["signals.compare_days"]
    assert (c["ok"] is False) == (after > 0) and c["count_after_clock"] == after, c
    assert leaking(report) == ({"signals.compare_days"} if after else set())
    assert report["ok"] == (after == 0) and report["leaks"] == len(leaking(report))


def test_bypassed_cap_is_caught(seeded: Database, tmp_path: Path, monkeypatch):
    set_clock_offset(CLOCK - realnow())
    clean = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))
    assert by_name(clean)["markets.latest_price"]["ok"] is True

    async def uncapped_latest(self, symbol):            # the bug the check exists to catch: a read that forgets the cap
        cur = await self.conn.execute("SELECT * FROM prices WHERE symbol=? ORDER BY ts DESC LIMIT 1", (symbol,))
        r = await cur.fetchone()
        return PricePoint(**{**dict(r), "ts": datetime.fromisoformat(r["ts"])}) if r else None
    monkeypatch.setattr(Database, "latest_price", uncapped_latest)

    report = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))
    c = by_name(report)["markets.latest_price"]
    assert c["ok"] is False and c["status"] == "leak" and c["count_after_clock"] == len(SYMBOLS)
    assert datetime.fromisoformat(c["newest_ts"]) == STOP and c["after_clock"]
    assert report["ok"] is False and "markets.latest_price" in leaking(report)
    assert report["leaks"] == len(leaking(clean)) + 1       # one more than before, nothing else changed


def test_another_replays_rows_coming_back_is_a_leak(seeded: Database, tmp_path: Path, monkeypatch):
    """The time cap cannot catch this one: the old replay's rows before the clock are in the past. Only the partition
    does, and the check must notice when a read forgets it."""
    set_clock_offset(CLOCK - realnow())
    clean = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))
    assert by_name(clean)["history.replay_rows_hidden"]["ok"] is True

    async def unpartitioned_signals(self, name=None, limit=500):     # capped by time, blind to replay_id
        cur = await self.conn.execute("SELECT * FROM signals WHERE ts<=? ORDER BY ts DESC LIMIT ?", (CLOCK.isoformat(), limit))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d.pop("id"); d.pop("replay_id"); d["ts"] = datetime.fromisoformat(d["ts"]); d["components"] = json.loads(d["components"])
            out.append(Signal(**d))
        out.reverse()
        return out
    monkeypatch.setattr(Database, "signals", unpartitioned_signals)

    report = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))
    c = by_name(report)["history.replay_rows_hidden"]
    assert c["status"] == "leak" and c["ok"] is False
    assert c["leaked_replay_rows"]["signals"] == c["hidden_replay_rows"]["signals"] > 0
    assert c["leaked_replay_rows"]["region_stats"] == 0 and c["leaked_replay_rows"]["cargo"] == 0
    assert c["count_after_clock"] == c["leaked_replay_rows"]["signals"] and c["after_clock"]
    assert by_name(report)["signals.latest"]["ok"] is True          # by time alone the same rows look fine
    assert report["ok"] is False and report["leaks"] == len(leaking(clean)) + 1

    # inside the old replay its rows are legitimately visible: nothing to hide, nothing leaked
    monkeypatch.undo()
    monkeypatch.setattr(replay, "_active", _Replay(OLD_REPLAY))
    inside = by_name(run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path)))["history.replay_rows_hidden"]
    assert inside["ok"] is True and inside["current_replay"] == OLD_REPLAY
    assert all(v == 0 for v in inside["hidden_replay_rows"].values()), inside


def test_old_database_without_replay_columns_is_read_without_a_partition(tmp_path: Path):
    """The CLI opens the configured file read-only and never migrates: a file from an older build has no replay_id
    on the three tables, so the reads use no partition and the check says so instead of failing."""
    path = tmp_path / "old.sqlite"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE cargo (id INTEGER PRIMARY KEY AUTOINCREMENT, mmsi INTEGER, ts TEXT, draught_m REAL, sog_kn REAL,
          laden_fraction REAL, cargo_tonnes REAL, cargo_bbl REAL, method TEXT, confidence REAL, state TEXT);
        CREATE TABLE signals (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, name TEXT, value REAL, zscore REAL, direction TEXT,
          strength REAL, components TEXT, explanation TEXT);
        CREATE TABLE region_stats (region TEXT, ts TEXT, vessels INTEGER, laden_vessels INTEGER, laden_tonnes REAL, laden_bbl REAL,
          floating_storage_bbl REAL, loadings_bbl_per_day REAL, discharges_bbl_per_day REAL, avg_laden_speed_kn REAL,
          PRIMARY KEY(region, ts));
        INSERT INTO signals (ts, name, value, direction, strength, components, explanation)
          VALUES (?, 'composite', 0.5, 'long', 0.5, '{}', '');
        INSERT INTO region_stats VALUES ('GLOBAL', ?, 1, 1, 1, 1, 0, 0, 0, 12.0);
        INSERT INTO cargo (mmsi, ts, laden_fraction, cargo_tonnes, cargo_bbl, method, confidence, state)
          VALUES (100, ?, 0.5, 1, 2, 'draught', 0.5, 'laden');
    """.replace("?", f"'{(CLOCK - timedelta(hours=1)).isoformat()}'"))
    con.commit(); con.close()

    async def go():
        db = await leakcheck.ReadOnlyDatabase(path).connect()
        try:
            assert db._replay_tables == frozenset() and db.replay_filter(table="signals") == ("(1=1)", [])
            assert len(await db.signals()) == 1 and len(await db.region_stats()) == 1 and set(await db.latest_cargo()) == {100}
            assert len(await db.cargo_history(100)) == 1
            report = await leakcheck.run(db, CLOCK, data_dir=tmp_path, set_clock=True)
        finally:
            await db.close()
        return report
    report = run(go())
    c = by_name(report)["history.replay_rows_hidden"]
    assert c["ok"] is True and c["hidden_replay_rows"] == {} and "No replay_id column" in c["detail"]
    assert c["status"] != "error"


def test_research_window_after_the_clock_is_a_leak_but_run_time_is_not(seeded: Database, tmp_path: Path):
    set_clock_offset(CLOCK - realnow())
    before = by_name(run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path)))
    assert before["research.runs"]["ok"] is True and before["research.runs"]["runs"] == 1
    # the run's own ts is "now" (later than the clock) and is only informational
    assert datetime.fromisoformat(before["research.runs"]["newest_run_ts"]) > CLOCK

    write_runs(tmp_path, CLOCK - timedelta(days=1), CLOCK + timedelta(days=10))
    report = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))
    c = by_name(report)["research.runs"]
    assert c["ok"] is False and c["count_after_clock"] == 1 and c["window_end_after_clock"] == ["r1"]
    assert "research.runs" in leaking(report) and report["ok"] is False


def test_clock_not_in_force_is_itself_a_leak(seeded: Database, tmp_path: Path):
    report = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path))          # wall clock: the replay clock is not set
    c = by_name(report)["clock.in_force"]
    assert report["in_force"] is False and c["status"] == "leak" and "not the replay clock" in c["detail"]
    assert report["ok"] is False
    # with set_clock=True the check puts the clock there itself and restores it afterwards
    report = run(leakcheck.run(seeded, CLOCK, data_dir=tmp_path, set_clock=True))
    assert report["in_force"] is True and "clock.in_force" not in by_name(report)
    assert abs((realnow() - datetime.now(UTC)).total_seconds()) < 1
    from tankerwatch.models import clock_offset
    assert clock_offset() == timedelta(0)


def test_http_client_probe_and_timestamp_parsing():
    class Resp:
        def __init__(self, status, body):
            self.status_code, self._body = status, body

        def json(self):
            return self._body

    class Client:
        def get(self, path):
            if path.startswith("/api/signals"):
                return Resp(200, {"latest": {"ts": (CLOCK + timedelta(hours=3)).isoformat()}, "history": []})
            if path.startswith("/api/markets/prices"):
                return Resp(200, {"bars": [{"t": int(CLOCK.timestamp() * 1000) - 3600_000, "c": 1.0}]})
            return Resp(404, {"detail": "no"})

    set_clock_offset(CLOCK - realnow())
    rep = leakcheck._Report(CLOCK, True)
    run(leakcheck._probe_http(rep, Client()))
    checks = {c["name"]: c for c in rep.checks}
    assert checks["http.signals"]["status"] == "leak" and checks["http.signals"]["count_after_clock"] == 1
    assert checks["http.markets.prices"]["status"] == "ok" and checks["http.markets.prices"]["newest_ts"]
    assert checks["http.news"]["status"] == "ok" and checks["http.news"]["http_status"] == 404

    assert leakcheck.to_ts("2026-11-28") == datetime(2026, 11, 28, tzinfo=UTC)
    assert leakcheck.to_ts("2026-11-28T10:00:00Z") == datetime(2026, 11, 28, 10, tzinfo=UTC)
    assert leakcheck.to_ts(int(CLOCK.timestamp() * 1000)) == CLOCK and leakcheck.to_ts(CLOCK.timestamp()) == CLOCK
    assert leakcheck.to_ts("not a date") is None and leakcheck.to_ts(3) is None and leakcheck.to_ts(True) is None
    assert leakcheck.parse_clock("2026-11-28") == datetime(2026, 11, 28, tzinfo=UTC)
    with pytest.raises(ValueError):
        leakcheck.parse_clock("yesterday")


# ------------------------------------------------------------------------------------ CLI
def test_cli_sets_the_clock_reads_only_and_exits_on_leaks(tmp_path: Path, capsys):
    path = tmp_path / "cli.sqlite"
    db = run(Database(path).connect())
    run(seed(db))
    run(db.close())
    write_runs(tmp_path, CLOCK - timedelta(days=1))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    rc = leakcheck.main(["--at", CLOCK.isoformat(), "--db", str(path), "--data-dir", str(tmp_path), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert report["database"] == str(path) and report["in_force"] is True and report["errors"] == 0
    assert rc == (0 if report["ok"] else 1) and leaking(report) <= {"signals.compare_days"}
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest        # read-only: the file is untouched
    from tankerwatch.models import clock_offset
    assert clock_offset() == timedelta(0)                                  # the offset is restored

    # the plain summary and the replay_cli shim
    rc2 = replay_cli.main(["leakcheck", "--at", CLOCK.date().isoformat(), "--db", str(path), "--data-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc2 == rc and out.startswith("leak check at ") and "hidden_by_cap=" in out and "cap.prices" in out
    assert replay_cli.main([]) == 2 and replay_cli.main(["bogus"]) == 2
    assert leakcheck.main(["--at", "2026-11-28", "--db", str(tmp_path / "missing.sqlite")]) == 2
    assert leakcheck.main(["--at", "nope", "--db", str(path)]) == 2


# ------------------------------------------------------------------------------------ HTTP route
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


def test_http_leakcheck_on_a_running_step_replay(client, tmp_path: Path):
    db = client.portal_db
    client.portal.call(seed, db)
    write_runs(tmp_path, CLOCK - timedelta(days=1))
    r = client.get("/api/sim/replay/none/leakcheck")
    assert r.status_code == 404 and r.json()["detail"] == "no replay with id none"

    day = CLOCK.date().isoformat()
    r = client.post("/api/sim/replay", json={"start": day, "end": (CLOCK + timedelta(days=3)).date().isoformat(),
                                             "mode": "step", "symbols": list(SYMBOLS)})
    assert r.status_code == 200, r.text
    rid = r.json()["replay_id"]
    st = client.get(f"/api/sim/replay/{rid}").json()
    assert st["waiting"] is True and st["clock"] == f"{day}T23:59:59+00:00"  # step-mode holds land at end of day (finding 4b)

    r = client.get(f"/api/sim/replay/{rid}/leakcheck")
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["replay_id"] == rid and report["replay_status"] == "running"
    assert report["clock"] == st["clock"] and report["in_force"] is True and report["errors"] == 0
    checks = by_name(report)
    clock = datetime.fromisoformat(st["clock"])
    for t in TABLES:
        assert checks[f"cap.{t}"]["hidden_by_cap"] > 0, t
    for name in ("ships.latest_positions", "markets.latest_price", "markets.screen.quotes", "signals.latest",
                 "news.recent", "briefing", "aircraft.latest", "research.runs"):
        c = checks[name]
        assert c["ok"] is True and datetime.fromisoformat(c["newest_ts"]) <= clock + DRIFT, c
    assert leaking(report) <= {"signals.compare_days"}       # the Compare screen's whole-day spans (docs/HANDOFF-B.md)

    # after a step the clock has moved; the report follows the session's clock
    client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": "Decision: hold"})
    assert client.post(f"/api/sim/replay/{rid}/step").status_code == 200
    for _ in range(100):
        time.sleep(0.1)
        st = client.get(f"/api/sim/replay/{rid}").json()
        if st["waiting"]:
            break
    next_day = (CLOCK + timedelta(days=1)).date().isoformat()
    assert st["waiting"] is True and st["clock"] == f"{next_day}T23:59:59+00:00"   # one trading day per step (finding 4b)
    report = client.get(f"/api/sim/replay/{rid}/leakcheck").json()
    assert report["clock"] == st["clock"] and report["in_force"] is True
    assert datetime.fromisoformat(by_name(report)["markets.latest_price"]["newest_ts"]) == datetime.fromisoformat(st["clock"]).replace(hour=23, minute=0, second=0)
    assert client.post(f"/api/sim/replay/{rid}/stop").json()["status"] == "stopped"


# ------------------------------------------------------------------------------ Donald's gaps (PR #20 follow-up)
def test_daily_bar_whose_day_is_not_over_is_a_leak(seeded, tmp_path: Path):
    """Gap (b): a ':1d' bar stamped at midnight of the clock's own day passes the ts cap but holds that day's close."""
    db, data_dir = seeded, tmp_path
    day0 = CLOCK.replace(hour=0, minute=0, second=0)
    run(db.add_prices([PricePoint(symbol="USO", ts=day0, close=55.5, source="yahoo:1d"),
                       PricePoint(symbol="USO", ts=(CLOCK - timedelta(days=1)).replace(hour=23, minute=59, second=59),
                                  close=54.0, source="yahoo:1d")]))
    set_clock_offset(CLOCK - realnow())
    report = run(leakcheck.run(db, CLOCK, data_dir=data_dir))
    c = by_name(report)["prices.daily_bar_day_over"]
    assert c["status"] == "leak" and c["day_not_over"] == 1 and "USO" in c["detail"]
    # re-stamped at the end of its day the same bar is hidden by the cap, and the check is clean
    run(db.conn.execute("UPDATE prices SET ts=? WHERE symbol='USO' AND close=55.5", (day0.replace(hour=23, minute=59, second=59).isoformat(),)))
    run(db.conn.commit())
    report = run(leakcheck.run(db, CLOCK, data_dir=data_dir))
    c = by_name(report)["prices.daily_bar_day_over"]
    assert c["status"] == "ok" and c["day_not_over"] == 0


def test_score_is_checked_by_value_on_a_running_replay(client, tmp_path: Path):
    """Gap (a): the benchmark's last_close must be the close at the clock; a value from a later bar is a leak."""
    db = client.portal_db
    client.portal.call(seed, db)
    day = CLOCK.date().isoformat()
    r = client.post("/api/sim/replay", json={"start": day, "end": (CLOCK + timedelta(days=3)).date().isoformat(),
                                             "mode": "step", "symbols": list(SYMBOLS)})
    rid = r.json()["replay_id"]
    report = client.get(f"/api/sim/replay/{rid}/leakcheck").json()
    c = by_name(report)["score.by_value"]
    # at the start hold the benchmark has not entered yet (it buys at the first bar after the hold, Donald's 13)
    assert c["status"] == "ok" and c["last_close"] is None and c["final"] is False, c
    client.post(f"/api/sim/replay/{rid}/note", json={"account": "donald", "text": "Decision: hold"})
    assert client.post(f"/api/sim/replay/{rid}/step").status_code == 200
    for _ in range(100):
        time.sleep(0.1)
        if client.get(f"/api/sim/replay/{rid}").json()["waiting"]:
            break
    c = by_name(client.get(f"/api/sim/replay/{rid}/leakcheck").json())["score.by_value"]
    assert c["status"] == "ok" and c["last_close"] == c["expected_last_close"] and c["last_close"] is not None, c
    # a score that quoted a later close would be caught
    from tankerwatch import replay as rp
    session = rp.get(rid)
    real_score = session.score

    async def leaky_score():
        s = await real_score()
        s["benchmark_uso"]["last_close"] = 999.0
        return s
    session.score = leaky_score  # type: ignore[method-assign]
    report = client.get(f"/api/sim/replay/{rid}/leakcheck").json()
    c = by_name(report)["score.by_value"]
    assert c["status"] == "leak" and "later bar" in c["detail"] and report["ok"] is False
    session.score = real_score  # type: ignore[method-assign]
    assert client.post(f"/api/sim/replay/{rid}/stop").json()["status"] == "stopped"
