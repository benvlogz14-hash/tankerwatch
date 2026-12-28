"""One database per data mode, legacy rename, clock-capped reads and the briefing/replay columns (builder B)."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-dbmodes-"))

import pytest  # noqa: E402

from tankerwatch import db as dbmod  # noqa: E402
from tankerwatch import models, replay  # noqa: E402
from tankerwatch.config import settings  # noqa: E402
from tankerwatch.db import Database, db_path_for_mode, legacy_db_path, migrate_legacy_db  # noqa: E402
from tankerwatch.models import (Aircraft, CargoEstimate, Fill, Order, Position, PricePoint, RegionStats, Signal,  # noqa: E402
                                set_clock_offset, utcnow)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _wall_clock():
    set_clock_offset(None)
    yield
    set_clock_offset(None)


# ------------------------------------------------------------------------------------ file per mode
def test_path_per_mode(tmp_path: Path):
    assert db_path_for_mode("simulation", tmp_path) == tmp_path / "tankerwatch-simulation.sqlite"
    assert db_path_for_mode("live", tmp_path) == tmp_path / "tankerwatch-live.sqlite"
    assert db_path_for_mode("hybrid", tmp_path) == tmp_path / "tankerwatch-hybrid.sqlite"
    assert db_path_for_mode("LIVE ", tmp_path).name == "tankerwatch-live.sqlite"
    assert db_path_for_mode("garbage", tmp_path).name == "tankerwatch-simulation.sqlite"
    assert legacy_db_path(tmp_path) == tmp_path / "tankerwatch.sqlite"


def test_default_database_follows_data_mode(tmp_path: Path, monkeypatch):
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    monkeypatch.setitem(settings.data, "data_mode", "live")
    d = Database()
    assert d.path == tmp_path / "tankerwatch-live.sqlite" and d.mode == "live"
    monkeypatch.setitem(settings.data, "data_mode", "hybrid")
    assert Database().path.name == "tankerwatch-hybrid.sqlite"
    assert Database(mode="simulation").path.name == "tankerwatch-simulation.sqlite"
    explicit = Database(tmp_path / "x.sqlite")
    assert explicit.path == tmp_path / "x.sqlite" and explicit.mode is None


def test_legacy_file_renamed_to_simulation_on_first_start(tmp_path: Path, monkeypatch):
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    monkeypatch.setitem(settings.data, "data_mode", "simulation")
    legacy = legacy_db_path(tmp_path)

    async def seed():
        old = await Database(legacy).connect()
        await old.set_kv("hello", "legacy")
        await old.close()
    run(seed())
    assert legacy.exists() and not db_path_for_mode("simulation", tmp_path).exists()

    async def open_sim():
        d = await Database().connect()
        try:
            return d.path, await d.get_kv("hello")
        finally:
            await d.close()
    path, val = run(open_sim())
    assert path == tmp_path / "tankerwatch-simulation.sqlite" and val == "legacy"
    assert not legacy.exists()
    assert not legacy.with_name("tankerwatch.sqlite-wal").exists()
    # idempotent: nothing to do the second time, and a legacy file never overwrites an existing sim file
    assert migrate_legacy_db(tmp_path) is None
    legacy.write_bytes(b"junk")
    assert migrate_legacy_db(tmp_path) is None and legacy.exists()
    # an explicit path never triggers the rename of a legacy file sitting next to it
    other = tmp_path / "elsewhere" / "tankerwatch.sqlite"
    other.parent.mkdir()
    other.write_bytes(b"")

    async def explicit():
        d = await Database(tmp_path / "elsewhere" / "custom.sqlite").connect()
        await d.close()
    run(explicit())
    assert other.exists() and not (tmp_path / "elsewhere" / "tankerwatch-simulation.sqlite").exists()


def test_switch_mode_swaps_file_in_place(tmp_path: Path, monkeypatch):
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    monkeypatch.setitem(settings.data, "data_mode", "simulation")

    async def go():
        d = await Database().connect()
        holder = d                                   # another module keeping the same reference
        await d.set_kv("who", "sim")
        assert await d.switch_mode("simulation") is False
        assert await d.switch_mode("live") is True
        assert holder.path.name == "tankerwatch-live.sqlite" and holder.mode == "live"
        assert await holder.get_kv("who") is None   # a different file
        await holder.set_kv("who", "live")
        settings.data["data_mode"] = "simulation"
        assert await d.switch_mode() is True        # default: the configured mode
        assert await d.get_kv("who") == "sim"
        info = d.info()
        assert info["mode"] == "simulation" and info["connected"] and info["path"].endswith("tankerwatch-simulation.sqlite")
        await d.close()
    run(go())
    assert (tmp_path / "tankerwatch-live.sqlite").exists() and (tmp_path / "tankerwatch-simulation.sqlite").exists()


def test_scheduler_switches_database_on_data_mode_change(tmp_path: Path, monkeypatch):
    from tankerwatch.scheduler import Scheduler
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    monkeypatch.setitem(settings.data, "data_mode", "simulation")
    monkeypatch.setenv("TW_APP__NO_SCHEDULER", "1")

    class Bot:
        running = False
        rebuilt = 0

        async def rebuild_broker(self):
            self.rebuilt += 1

    async def go():
        d = await Database().connect()
        sched = Scheduler(d)
        sched.bot = Bot()
        assert await sched.apply_data_mode_db() is False
        settings.data["data_mode"] = "live"
        assert await sched.apply_data_mode_db() is True
        assert sched.db is d and d.path.name == "tankerwatch-live.sqlite" and sched.bot.rebuilt == 1
        assert sched.summary()["db"]["mode"] == "live"
        # restart() takes the same path (disabled scheduler: no connectors start)
        settings.data["data_mode"] = "hybrid"
        await sched.restart()
        assert d.path.name == "tankerwatch-hybrid.sqlite"
        await d.close()
        # a db object without switch_mode is left alone
        class Plain:
            path = tmp_path / "p.sqlite"
        assert await Scheduler(Plain()).apply_data_mode_db() is False
    run(go())


# ------------------------------------------------------------------------------------ read cap
def _seed_past_future(db: Database, now: datetime):
    past, future = now - timedelta(hours=1), now + timedelta(hours=1)

    async def go():
        await db.add_positions([Position(mmsi=1, ts=past, lat=1, lon=1, sog_kn=10, source="t"),
                                Position(mmsi=1, ts=future, lat=2, lon=2, sog_kn=11, source="t"),
                                Position(mmsi=2, ts=future, lat=3, lon=3, source="t")])
        await db.add_cargo([CargoEstimate(mmsi=1, ts=past, cargo_bbl=10, state="laden"),
                            CargoEstimate(mmsi=1, ts=future, cargo_bbl=99, state="ballast"),
                            CargoEstimate(mmsi=2, ts=future, cargo_bbl=5)])
        await db.upsert_aircraft([Aircraft(icao24="a", ts=past, lat=0, lon=0), Aircraft(icao24="b", ts=future, lat=0, lon=0)])
        await db.record_aircraft_count(past, 10)
        await db.record_aircraft_count(future, 20)
        await db.add_prices([PricePoint(symbol="USO", ts=past, close=70.0, source="t"),
                             PricePoint(symbol="USO", ts=future, close=99.0, source="t"),
                             PricePoint(symbol="USO", ts=past - timedelta(days=1), close=60.0, source="t")])
        await db.add_signal(Signal(ts=past, name="s", value=0.1))
        await db.add_signal(Signal(ts=future, name="s", value=0.9))
        await db.add_region_stats([RegionStats(region="GLOBAL", ts=past, vessels=1),
                                   RegionStats(region="GLOBAL", ts=future, vessels=99)])
    run(go())
    return past, future


def test_read_cap_hides_future_rows_everywhere(tmp_path: Path):
    db = run(Database(tmp_path / "cap.sqlite").connect())
    now = utcnow().replace(microsecond=0)
    past, future = _seed_past_future(db, now)

    async def snapshot():
        return {
            "latest_positions": [(p.mmsi, p.ts) for p in await db.latest_positions()],
            "track": [p.ts for p in await db.track(1, hours=48)],
            "track_newest": [p.ts for p in await db.track(1, hours=48, newest=True)],
            "between": [p.ts for p in await db.positions_between(now - timedelta(days=1), now + timedelta(days=1))],
            "latest_cargo": {m: c.ts for m, c in (await db.latest_cargo()).items()},
            "cargo_history": [c.ts for c in await db.cargo_history(1)],
            "aircraft": sorted(a.icao24 for a in await db.list_aircraft(max_age_minutes=600)),
            "aircount": [n for _, n in await db.aircraft_count_history()],
            "prices": [p.close for p in await db.prices("USO")],
            "latest_price": (await db.latest_price("USO")).close,
            "daily": [p.close for p in await db.daily_closes("USO", days=5)],
            "signals": [s.value for s in await db.signals()],
            "signals_named": [s.value for s in await db.signals("s", limit=1)],
            "regions": [r.vessels for r in await db.region_stats("GLOBAL")],
            "regions_all": [r.vessels for r in await db.region_stats()],
        }

    try:
        s = run(snapshot())                                   # wall clock: the future hour is hidden
        assert s["latest_positions"] == [(1, past)]
        assert s["track"] == [past] and s["track_newest"] == [past] and s["between"] == [past]
        assert s["latest_cargo"] == {1: past} and s["cargo_history"] == [past]
        assert s["aircraft"] == ["a"] and s["aircount"] == [10]
        assert s["prices"] == [60.0, 70.0] and s["latest_price"] == 70.0
        assert s["daily"][-1] == 70.0 and 99.0 not in s["daily"]
        assert s["signals"] == [0.1] and s["signals_named"] == [0.1]
        assert s["regions"] == [1] and s["regions_all"] == [1]

        set_clock_offset(timedelta(hours=2))                  # clock moves past the "future" rows: visible
        s = run(snapshot())
        assert sorted(s["latest_positions"]) == [(1, future), (2, future)]
        assert s["track"] == [past, future] and s["latest_cargo"] == {1: future, 2: future}
        assert s["aircraft"] == ["a", "b"] and s["aircount"] == [10, 20]
        assert s["latest_price"] == 99.0 and s["signals"] == [0.1, 0.9] and s["regions"] == [1, 99]

        set_clock_offset(-timedelta(hours=3))                 # clock moved back before everything: nothing
        s = run(snapshot())
        assert s["latest_positions"] == [] and s["prices"] == [60.0] and s["signals"] == [] and s["regions"] == []
    finally:
        set_clock_offset(None)
        run(db.close())


def test_read_cap_helpers():
    set_clock_offset(None)
    assert abs((models.read_cap() - models.utcnow()).total_seconds()) < 1
    assert abs((models.realnow_capped() - models.realnow()).total_seconds()) < 1
    set_clock_offset(-timedelta(days=3))
    assert models.realnow_capped() < models.realnow() - timedelta(days=2)
    set_clock_offset(timedelta(days=3))
    assert abs((models.realnow_capped() - models.realnow()).total_seconds()) < 1   # never ahead of the wall clock
    set_clock_offset(None)


# ------------------------------------------------------------------------------------ migration
OLD_SCHEMA = """
CREATE TABLE orders (id TEXT PRIMARY KEY, ts TEXT, symbol TEXT, side TEXT, qty REAL, type TEXT, limit_price REAL,
  status TEXT, broker TEXT, note TEXT, account TEXT NOT NULL DEFAULT 'bot');
CREATE TABLE fills (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, ts TEXT, symbol TEXT, side TEXT, qty REAL,
  price REAL, commission REAL, account TEXT NOT NULL DEFAULT 'bot');
INSERT INTO orders VALUES ('o1', '2026-01-01T00:00:00+00:00', 'USO', 'buy', 10, 'market', NULL, 'filled', 'paper', '', 'donald');
INSERT INTO fills (order_id, ts, symbol, side, qty, price, commission, account)
  VALUES ('o1', '2026-01-01T00:00:01+00:00', 'USO', 'buy', 10, 70.0, 0.0, 'donald');
"""


def test_migration_adds_briefing_and_replay_columns(tmp_path: Path):
    path = tmp_path / "old.sqlite"
    con = sqlite3.connect(path)
    con.executescript(OLD_SCHEMA)
    con.commit()
    con.close()

    async def go():
        db = await Database(path).connect()
        cols_o = {c["name"] for c in await db._columns("orders")}
        cols_f = {c["name"] for c in await db._columns("fills")}
        assert {"briefing_json", "replay_id"} <= cols_o and "replay_id" in cols_f
        old = (await db.orders(account="donald"))[0]
        assert old.briefing_json is None and old.replay_id is None
        f = (await db.fills(account="donald"))[0]
        assert f.replay_id is None

        ts = datetime(2026, 2, 1, tzinfo=timezone.utc)
        o = Order(id="o2", ts=ts, symbol="USO", side="buy", qty=5, account="donald", briefing_json='{"ready": true}',
                  replay_id="rp-abc", kind="signal")
        await db.upsert_order(o)
        got = (await db.orders(account="donald", replay_id="rp-abc"))
        assert len(got) == 1 and got[0].briefing_json == '{"ready": true}' and got[0].replay_id == "rp-abc"
        assert got[0].kind == "signal" and old.kind is None and "kind" in cols_o
        # a status update written without the fields keeps them
        await db.upsert_order(Order(id="o2", ts=ts, symbol="USO", side="buy", qty=5, account="donald", status="filled"))
        got = (await db.orders(account="donald", replay_id="rp-abc"))[0]
        assert got.status == "filled" and got.briefing_json == '{"ready": true}' and got.replay_id == "rp-abc"
        assert got.kind == "signal"
        await db.add_fill(Fill(order_id="o2", ts=ts, symbol="USO", side="buy", qty=5, price=71.0, account="donald",
                               replay_id="rp-abc"))
        fills = await db.fills(account="donald", replay_id="rp-abc")
        assert len(fills) == 1 and fills[0].replay_id == "rp-abc"
        # builder B's partitions: the default is the ACTIVE book (outside a replay: practice rows, replay_id NULL),
        # ``None`` = practice rows only, ``ANY_REPLAY`` = every partition.
        assert len(await db.fills(account=None)) == 1 and len(await db.fills(account=None, replay_id=None)) == 1
        assert len(await db.fills(account=None, replay_id=dbmod.ANY_REPLAY)) == 2
        assert [o.id for o in await db.orders(account=None, replay_id=None)] == ["o1"]
        assert [o.id for o in await db.orders(account=None, replay_id=dbmod.ANY_REPLAY)] == ["o2", "o1"]
        await db.close()
    run(go())


def test_orders_and_fills_are_stamped_with_the_active_replay(tmp_path: Path, monkeypatch):
    class FakeSession:
        id = "rp-live"
        status = "running"

    async def go():
        db = await Database(tmp_path / "stamp.sqlite").connect()
        monkeypatch.setattr(replay, "_active", FakeSession())
        assert replay.current_id() == "rp-live"
        o = Order(id="o9", ts=utcnow(), symbol="USO", side="buy", qty=1, account="donald")
        await db.upsert_order(o)
        assert o.replay_id == "rp-live"
        f = Fill(order_id="o9", ts=utcnow(), symbol="USO", side="buy", qty=1, price=70.0, account="donald")
        await db.add_fill(f)
        assert f.replay_id == "rp-live"
        monkeypatch.setattr(replay, "_active", None)
        assert replay.current_id() is None
        o2 = Order(id="o10", ts=utcnow(), symbol="USO", side="buy", qty=1, account="donald")
        await db.upsert_order(o2)
        assert o2.replay_id is None
        assert [x.id for x in await db.orders(account="donald", replay_id="rp-live")] == ["o9"]
        assert len(await db.fills(account="donald", replay_id="rp-live")) == 1
        await db.close()
    run(go())


def test_price_span_and_bars_between(tmp_path: Path):
    async def go():
        db = await Database(tmp_path / "span.sqlite").connect()
        t0 = utcnow().replace(microsecond=0) - timedelta(days=2)
        await db.add_prices([PricePoint(symbol="USO", ts=t0 + timedelta(hours=h), close=70 + h, source="t") for h in range(72)])
        lo, hi = await db.price_span(["USO", "BNO"])
        assert lo == t0 and hi == t0 + timedelta(hours=71)           # uncapped: reports the whole history
        capped = await db.price_bars_between(["USO"], t0, t0 + timedelta(days=5))
        assert capped and capped[-1].ts <= utcnow()
        full = await db.price_bars_between(["USO"], t0, t0 + timedelta(days=5), uncapped=True)
        assert len(full) == 72 and len(full) > len(capped)
        assert await db.price_span([]) == (None, None) and await db.price_bars_between([], t0, hi) == []
        await db.close()
    run(go())


def test_fill_bar_ts_and_replay_notes_table(tmp_path: Path):
    async def go():
        db = await Database(tmp_path / "bar.sqlite").connect()
        ts = datetime(2026, 2, 1, tzinfo=timezone.utc)
        await db.add_fill(Fill(order_id="o1", ts=ts, symbol="USO", side="buy", qty=1, price=70.0, account="donald",
                               bar_ts=ts + timedelta(hours=1)))
        await db.add_fill(Fill(order_id="o2", ts=ts, symbol="USO", side="buy", qty=1, price=70.0, account="donald"))
        f = await db.fills(account="donald")
        assert f[0].bar_ts == ts + timedelta(hours=1) and f[1].bar_ts is None
        rec = await db.add_replay_note("rp-1", ts, "donald", "Decision: hold")
        assert rec["ts"] == ts.isoformat() and rec["id"] == 1
        await db.add_replay_note("rp-1", ts + timedelta(days=1), "donald", "Decision: buy")
        await db.add_replay_note("rp-2", ts, "jeffrey", "other replay")
        notes = await db.replay_notes("rp-1")
        assert [n["text"] for n in notes] == ["Decision: hold", "Decision: buy"]
        assert all(n["replay_id"] == "rp-1" for n in notes)
        assert not any(callable(getattr(db, name, None)) for name in ("update_replay_note", "delete_replay_note"))
        await db.close()
    run(go())


def test_scheduler_counts_real_practice_days_only_on_live_data(tmp_path: Path, monkeypatch):
    """R6: kv practice:real_days grows once per UTC day, only in live/hybrid with live AIS + a non-simulated price."""
    from tankerwatch.scheduler import PRACTICE_LAST_REAL_DAY_KEY, PRACTICE_REAL_DAYS_KEY, PRACTICE_STARTED_KEY, Scheduler
    from tankerwatch.models import ConnectorStatus
    monkeypatch.setitem(settings.data["app"], "data_dir", str(tmp_path))
    monkeypatch.setitem(settings.data["trading"], "instrument", "USO")

    class Ais:
        name, kind = "aisstream", "ais"
        status = ConnectorStatus(name="aisstream", kind="ais", state="live")

    async def go():
        db = await Database(tmp_path / "practice.sqlite").connect()
        sched = Scheduler(db)
        sched.connectors = {"aisstream": Ais()}
        monkeypatch.setitem(settings.data, "data_mode", "simulation")     # restored at teardown: never leaks into other files
        assert await sched.count_real_day() is False                      # simulated data never counts
        monkeypatch.setitem(settings.data, "data_mode", "live")
        assert await sched.count_real_day() is False                      # no price yet
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow() - timedelta(minutes=5), close=70.0, source="simulator:tick")])
        assert await sched.count_real_day() is False                      # simulated price source
        await db.add_prices([PricePoint(symbol="USO", ts=utcnow() - timedelta(minutes=1), close=70.5, source="yahoo:5m")])
        Ais.status.state = "degraded"
        assert await sched.count_real_day() is False                      # AIS not live
        Ais.status.state = "live"
        assert await sched.count_real_day() is True
        assert await db.get_kv(PRACTICE_REAL_DAYS_KEY) == "1" and await db.get_kv(PRACTICE_STARTED_KEY)
        assert await db.get_kv(PRACTICE_LAST_REAL_DAY_KEY) == utcnow().date().isoformat()
        assert await sched.count_real_day() is False                      # same day: counted once
        await db.close()
    run(go())


# ------------------------------------------------------------------------------------ daily bars at end of day (C)
def test_migration_restamps_midnight_daily_bars_to_end_of_day(tmp_path: Path, caplog):
    """Finding 4a: ``*:1d`` rows stored at ``D 00:00:00`` (and any other non-23:59:59 instant) move to
    ``D 23:59:59+00:00``; the date label is unchanged; a (symbol, ts) collision keeps the bar already at the end
    of the day (the newer ingest) and lets a daily bar replace a tick; other sources and intraday rows are left
    alone; the migration is idempotent and logs once, only when it moved rows."""
    path = tmp_path / "eod.sqlite"
    con = sqlite3.connect(path)
    con.executescript(dbmod.SCHEMA)
    con.executemany("INSERT INTO prices VALUES (?,?,?,?,?,?,?,?)", [
        ("USO", "2026-01-01T00:00:00+00:00", 9.0, 11.0, 8.0, 10.0, 100, "simulator:1d"),
        ("USO", "2026-01-02T00:00:00+00:00", 1, 1, 1, 11.0, 1, "yahoo:1d"),        # older twin of the row below
        ("USO", "2026-01-02T23:59:59+00:00", 1, 1, 1, 11.5, 1, "yahoo:1d"),
        ("USO", "2026-01-03T14:30:00+00:00", 1, 1, 1, 12.0, 1, "yahoo:1d"),        # Yahoo's session-open stamp
        ("USO", "2026-01-03T23:59:59+00:00", None, None, None, 12.2, None, "simulator:tick"),
        ("USO", "2026-01-04T00:00:00+00:00", 1, 1, 1, 13.0, 1, "eia"),             # reference series: untouched
        ("USO", "2026-01-05T00:00:30+00:00", None, None, None, 13.3, None, "simulator:tick"),
        ("CL=F", "2026-01-01T00:00:00+00:00", 1, 1, 1, 70.0, 1, "simulator:1d"),
    ])
    con.commit()
    con.close()

    async def go():
        with caplog.at_level("WARNING", logger="tankerwatch.db"):
            db = await Database(path).connect()
        cur = await db.conn.execute("SELECT symbol, ts, close, source FROM prices ORDER BY symbol, ts")
        rows = [tuple(r) for r in await cur.fetchall()]
        again = await db._restamp_daily_bars()
        daily = await db.daily_closes("USO", days=4000, end=datetime(2026, 2, 1, tzinfo=timezone.utc))
        await db.close()
        return rows, again, daily

    rows, again, daily = run(go())
    assert rows == [
        ("CL=F", "2026-01-01T23:59:59+00:00", 70.0, "simulator:1d"),
        ("USO", "2026-01-01T23:59:59+00:00", 10.0, "simulator:1d"),
        ("USO", "2026-01-02T23:59:59+00:00", 11.5, "yahoo:1d"),       # the end-of-day row won; the midnight twin is gone
        ("USO", "2026-01-03T23:59:59+00:00", 12.0, "yahoo:1d"),       # the daily bar replaced the tick at that instant
        ("USO", "2026-01-04T00:00:00+00:00", 13.0, "eia"),
        ("USO", "2026-01-05T00:00:30+00:00", 13.3, "simulator:tick"),
    ]
    assert again == 0
    restamp_logs = [r for r in caplog.records if "re-stamped" in r.getMessage()]
    assert len(restamp_logs) == 1 and "3 daily bars" in restamp_logs[0].getMessage()   # 4 rows: 3 moved, 1 dropped
    assert "dropped 1" in restamp_logs[0].getMessage()
    # grouping by date still labels the same days
    assert [p.ts.date().isoformat() for p in daily] == ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05"]


def test_restamp_is_a_no_op_on_a_clean_database(tmp_path: Path, caplog):
    async def go():
        with caplog.at_level("WARNING", logger="tankerwatch.db"):
            db = await Database(tmp_path / "clean.sqlite").connect()
            await db.add_prices([PricePoint(symbol="USO", ts=datetime(2026, 1, 1, 23, 59, 59, tzinfo=timezone.utc), close=1.0,
                                            source="yahoo:1d")])
            n = await db._restamp_daily_bars()
            await db.close()
        return n

    assert run(go()) == 0
    assert not [r for r in caplog.records if "re-stamped" in r.getMessage()]

