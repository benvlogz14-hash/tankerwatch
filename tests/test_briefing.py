"""Pre-trade briefing: fresh, stale, missing and broken sources, market hours and the simulated clock. No network."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI

os.environ.setdefault("TW_CONFIG", os.path.join(tempfile.mkdtemp(prefix="tw-brief-"), "config.yaml"))  # never the real one

from tankerwatch import api_briefing, models
from tankerwatch.analytics import briefing
from tankerwatch.analytics.signals import FEATURES, SIGNAL_NAME
from tankerwatch.config import settings
from tankerwatch.db import Database
from tankerwatch.ingest import news
from tankerwatch.models import Aircraft, CargoEstimate, Position, PricePoint, RegionStats, Signal

NOW = datetime.now(timezone.utc).replace(microsecond=0)

UTC = timezone.utc
TUESDAY = datetime(2026, 12, 15, 17, tzinfo=UTC)       # noon in New York, markets open
SUNDAY = datetime(2026, 12, 13, 17, tzinfo=UTC)
FRIDAY_CLOSE = datetime(2026, 12, 11, 20, 55, tzinfo=UTC)
REQUIRED = {"positions", "cargo", "regions", "instrument_price", "wti_price", "signal"}


def at(monkeypatch, real, offset=timedelta(0), mode="live"):
    monkeypatch.setitem(settings.data, "data_mode", mode)
    monkeypatch.setattr(briefing, "realnow", lambda: real)
    monkeypatch.setattr(briefing, "utcnow", lambda: real + offset)
    monkeypatch.setattr(briefing, "clock_offset", lambda: offset)
    monkeypatch.setattr(briefing, "realnow_capped", lambda: min(real, real + offset))
    monkeypatch.setattr(briefing, "read_cap", lambda: real + offset)
    monkeypatch.setattr(briefing, "MIN_SHIPS", 3)          # fill() makes three


async def fill(db, now, real=None, src="yahoo:5m", quote=None, skip=()):
    """`quote` is the fund's last quote; futures trade on for an hour. A complete, fresh database as of `now` (the app's clock) and `real` (the wall clock)."""
    real = real or now
    m, ship = timedelta(minutes=1), "simulator" if src == "simulator" else "aisstream"
    if "positions" not in skip:
        await db.add_positions([Position(mmsi=i, ts=now - i * m, lat=1, lon=1, source=ship) for i in (1, 2, 3)])
    if "cargo" not in skip:
        await db.add_cargo([CargoEstimate(mmsi=i, ts=now - i * m, cargo_bbl=1e6 * i, confidence=0.5, state=s)
                            for i, s in ((1, "laden"), (2, "partial"), (3, "ballast"))])
    if "regions" not in skip:
        await db.add_region_stats([RegionStats(region="GLOBAL", ts=now - d, vessels=3, laden_bbl=b, floating_storage_bbl=5e5, avg_laden_speed_kn=12)
                                   for d, b in ((m, 3.3e6), (timedelta(days=1, hours=1), 3e6))])
    if "prices" not in skip:
        await db.add_prices([PricePoint(symbol=s, ts=quote + (s != "USO") * 60 * m if quote else now - 10 * m, close=c, source=src) for s, c in (("USO", 80), ("CL=F", 70), ("BZ=F", 74))])
    if "signal" not in skip:
        await db.add_signal(Signal(ts=now - m, name=SIGNAL_NAME, value=0.4, direction="long", strength=0.2,
                                   components={f: {"status": "ok", "contribution": 0.1} for f in FEATURES}))
    if "news" not in skip:
        await news.ensure_table(db)
        for i, t in enumerate(("OPEC+ extends oil output cuts", "Oil in the future")):
            await db.conn.execute("INSERT INTO news VALUES (?,?,?,?,?,?)", (f"https://e.com/{i}", news._stamp(real + timedelta(hours=i * 9 - 1)), t, "T", "opec", 1))
        await db.set_kv("news:checked", news._stamp(real - m))


def brief(tmp_path, seed, symbol="USO", wrap=None):
    async def go():
        db = await Database(tmp_path / f"{uuid.uuid4().hex}.sqlite").connect()
        try:
            await seed(db)
            before = db.conn.total_changes
            out = await briefing.build(wrap(db) if wrap else db, symbol)
            assert db.conn.total_changes == before     # read-only
            json.dumps(out, allow_nan=False)
            assert len(out["summary"]) <= 300 and "\u2014" not in json.dumps(out, ensure_ascii=False)
            assert out["ready"] == (not out["blockers"])
            return out, {s["name"]: s for s in out["sources"]}
        finally:
            await db.close()
    return asyncio.run(go())


def test_fresh_live(tmp_path, monkeypatch):
    at(monkeypatch, TUESDAY)

    async def seed(db):
        await fill(db, TUESDAY)
        await db.upsert_aircraft([Aircraft(icao24="a", ts=TUESDAY, lat=1, lon=1)])
        await db.set_kv("weather:latest", json.dumps({"ts": TUESDAY.isoformat(), "points": [{"name": "Red Sea", "wave_height_m": 2.0}]}))
        await db.add_prices([PricePoint(symbol="US_CRUDE_STOCKS_KBBL", ts=TUESDAY - timedelta(days=d), close=v, source="eia") for d, v in ((11, 420000), (18, 422000))])
    out, s = brief(tmp_path, seed, "uso")
    assert out["ready"] and not out["simulated"] and out["symbol"] == "USO"
    assert all(x["status"] == "ok" for x in out["sources"]) and {x["name"] for x in out["sources"] if x["required"]} == REQUIRED | {"news"}
    assert s["positions"]["data"]["ships_48h"] == 3 and s["cargo"]["data"]["cargo_bbl"] == 3_000_000
    assert "+10.0% in about 24 h" in s["regions"]["summary"] and "change over 7 days unknown" in s["regions"]["summary"]
    assert "-2.0M" in s["eia"]["summary"] and s["news"]["data"]["stories"] == 1  # the future-dated story is left out
    assert "USO 80.00" in out["summary"] and "WTI 70.00" in out["summary"]


@pytest.mark.parametrize("skip,name", [("positions", "positions"), ("cargo", "cargo"), ("regions", "regions"), ("prices", "instrument_price"),
                                       ("signal", "signal"), ("news", "news")])
def test_missing_required_blocks(tmp_path, monkeypatch, skip, name):
    at(monkeypatch, TUESDAY)
    out, s = brief(tmp_path, lambda db: fill(db, TUESDAY, skip=(skip,)))
    assert not out["ready"] and s[name]["status"] == "missing" and s[name]["summary"] and "NOT READY" in out["summary"]


def test_too_few_ships_blocks(tmp_path, monkeypatch):
    assert briefing.MIN_SHIPS == 50
    at(monkeypatch, TUESDAY)
    monkeypatch.setattr(briefing, "MIN_SHIPS", 4)
    out, s = brief(tmp_path, lambda db: fill(db, TUESDAY))
    assert not out["ready"] and s["positions"]["status"] != "ok" and "Only 3 ships" in s["positions"]["summary"]


def test_empty_and_stale(tmp_path, monkeypatch):
    async def nothing(db):
        pass
    at(monkeypatch, TUESDAY)
    out, s = brief(tmp_path, nothing)
    assert len(out["blockers"]) == 7 and all(x["status"] == "missing" for x in out["sources"])
    out, s = brief(tmp_path, lambda db: fill(db, TUESDAY - timedelta(hours=4)))
    assert not out["ready"] and {n for n in s if s[n]["status"] == "stale"} == REQUIRED | {"brent_price", "news"}
    assert "Out of date: 4.0 h old" in s["positions"]["summary"]


def test_future_rows_never_fresh(tmp_path, monkeypatch):
    at(monkeypatch, TUESDAY)
    out, s = brief(tmp_path, lambda db: fill(db, TUESDAY + timedelta(days=3)))
    assert not out["ready"] and all(s[n]["status"] != "ok" for n in REQUIRED | {"news"})


def test_one_broken_source(tmp_path, monkeypatch):
    at(monkeypatch, TUESDAY)

    async def seed(db):
        await fill(db, TUESDAY)
        await db.conn.execute("UPDATE signals SET components='{broken'")
        await db.conn.execute("DROP TABLE aircraft")
        await db.set_kv("weather:latest", "[]")
    out, s = brief(tmp_path, seed)
    assert {n for n in s if s[n]["status"] != "ok"} == {"signal", "aircraft", "weather", "eia"}
    assert len(out["blockers"]) == 1 and "Could not be read" in out["blockers"][0]


def test_weekend_and_reopening(tmp_path, monkeypatch):
    at(monkeypatch, SUNDAY)
    out, s = brief(tmp_path, lambda db: fill(db, SUNDAY, quote=FRIDAY_CLOSE))
    p = s["instrument_price"]
    assert out["ready"] and p["age_s"] > 40 * 3600 and p["age_s"] <= p["limit_s"] and "market is closed" in p["summary"]
    out, s = brief(tmp_path, lambda db: fill(db, SUNDAY, quote=FRIDAY_CLOSE - timedelta(hours=4)))  # died while the market was open
    assert s["instrument_price"]["status"] == s["wti_price"]["status"] == "stale"
    monday = datetime(2026, 12, 14, 14, 40, tzinfo=UTC)                                  # 10 min after the open
    at(monkeypatch, monday)
    _, s = brief(tmp_path, lambda db: fill(db, monday, quote=FRIDAY_CLOSE))
    assert s["instrument_price"]["status"] == "ok" and "before the market last closed" in s["instrument_price"]["summary"]
    assert s["wti_price"]["status"] == "stale"                                           # futures reopened on Sunday evening
    at(monkeypatch, monday + timedelta(minutes=30))
    _, s = brief(tmp_path, lambda db: fill(db, monday, quote=FRIDAY_CLOSE))
    assert s["instrument_price"]["status"] == "stale"


@pytest.mark.parametrize("symbol,start,end,hours", [
    ("USO", "2026-12-24T18:00", "2026-12-28T14:30", 0),       # early close, Christmas, weekend
    ("USO", "2026-12-14T00:00", "2026-12-19T00:00", 32.5),
    ("CL=F", "2026-12-11T22:00", "2026-12-13T23:00", 0),
    ("CL=F", "2026-12-14T21:00", "2026-12-14T23:30", 1.5),    # one-hour evening break
    ("USO", "2026-03-06T21:00", "2026-03-09T14:00", 0.5),     # clocks change over the weekend
    ("USO", "2026-04-02T20:00", "2026-04-06T13:30", 0),       # Good Friday
    ("USO", "2026-07-02T20:00", "2026-07-06T13:30", 0),       # 4 July on a Saturday
])
def test_open_seconds(symbol, start, end, hours):
    a, b = (datetime.fromisoformat(x).replace(tzinfo=UTC) for x in (start, end))
    assert briefing.open_seconds(symbol, a, b) == hours * 3600


def test_simulated_clock(tmp_path, monkeypatch):
    ahead = timedelta(days=40)
    at(monkeypatch, SUNDAY, ahead, "simulation")
    out, s = brief(tmp_path, lambda db: fill(db, SUNDAY + ahead, SUNDAY, "simulator", skip=("news",)))
    assert out["ready"] and out["simulated"] and "simulated" in out["summary"]
    assert not s["news"]["required"] and s["news"]["status"] == "missing"
    at(monkeypatch, SUNDAY, timedelta(0), "simulation")       # clock went back to real time: every row is now in the future
    assert not brief(tmp_path, lambda db: fill(db, SUNDAY + ahead, SUNDAY, "simulator"))[0]["ready"]
    at(monkeypatch, SUNDAY, ahead + timedelta(hours=30), "simulation")
    assert "Out of date" in brief(tmp_path, lambda db: fill(db, SUNDAY + ahead, SUNDAY, "simulator"))[0]["blockers"][0]


def test_live_ignores_leftover_simulation(tmp_path, monkeypatch):
    at(monkeypatch, TUESDAY)
    out, s = brief(tmp_path, lambda db: fill(db, TUESDAY, src="simulator"))
    assert not out["ready"] and all(s[n]["status"] == "missing" for n in REQUIRED)


def test_hybrid_uses_real_time_for_real_prices(tmp_path, monkeypatch):
    ahead = timedelta(days=9)
    at(monkeypatch, TUESDAY, ahead, "hybrid")
    out, s = brief(tmp_path, lambda db: fill(db, TUESDAY + ahead, TUESDAY, quote=TUESDAY - timedelta(minutes=70)))
    assert s["wti_price"]["status"] == "ok" and s["wti_price"]["age_s"] == 600 and s["news"]["status"] == "ok"
    assert out["simulated"] and out["blockers"][0].startswith("USO price: Out of date: 1.2 h old")


def test_replay_caps_news_and_real_time_sources(tmp_path, monkeypatch):
    """A replay 10 days back (the real models clock, offset with set_clock_offset): the briefing sees only news and EIA
    rows up to the replay clock, ages them against it, and nothing dated after the clock appears anywhere in it."""
    monkeypatch.setitem(settings.data, "data_mode", "live")
    monkeypatch.setattr(briefing, "MIN_SHIPS", 3)
    monkeypatch.setattr(briefing, "NEWS_HOURS", 24 * 3)
    real = models.realnow()
    models.set_clock_offset(timedelta(days=-10))
    try:
        clock = models.utcnow()
        assert models.realnow_capped() < real - timedelta(days=9)

        async def seed(db):
            await fill(db, clock, skip=("news",))                                   # ships, prices and signal as of the replay clock
            await news.ensure_table(db)
            for d, t in ((12, "OPEC+ extends oil output cuts"), (5, "Oil tanker seized near Hormuz"), (0, "Brent crude rises today")):
                await db.conn.execute("INSERT INTO news VALUES (?,?,?,?,?,?)",
                                      (f"https://e.com/{d}", news._stamp(real - timedelta(days=d)), t, "T", "opec", 1))
            await db.set_kv("news:checked", news._stamp(real))                    # the connector's wall-clock stamp
            await db.add_prices([PricePoint(symbol="US_CRUDE_STOCKS_KBBL", ts=real - timedelta(days=d), close=v, source="eia")
                                 for d, v in ((11, 420000), (3, 425000))])
        out, s = brief(tmp_path, seed)
        assert s["news"]["status"] == "ok" and s["news"]["data"]["stories"] == 1
        assert [h["title"] for h in s["news"]["data"]["headlines"]] == ["OPEC+ extends oil output cuts"]
        assert s["news"]["age_s"] == 0                                              # "checked" is shown as of the replay clock
        eia = s["eia"]["data"]["US_CRUDE_STOCKS_KBBL"]
        assert s["eia"]["status"] == "ok" and eia["value"] == 420000 and eia["previous"] is None
        assert abs(s["eia"]["age_s"] - 86400) < 5                                   # aged against the replay clock, not the wall clock
        assert datetime.fromisoformat(out["ts"]) <= clock + timedelta(seconds=1)
        text = json.dumps(out)
        assert "Oil tanker seized" not in text and "Brent crude rises" not in text and "425000" not in text
        for src in out["sources"]:
            if src["data"] and "quote_ts" in src["data"]:
                assert datetime.fromisoformat(src["data"]["quote_ts"]) <= clock
    finally:
        models.set_clock_offset(None)
    assert models.clock_offset() == timedelta(0)


def test_route(tmp_path, monkeypatch):
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()

        async def fake_db():
            return db
        monkeypatch.setattr(api_briefing, "get_db", fake_db)
        app = FastAPI()
        app.include_router(api_briefing.router)
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://t") as c:
                r = await c.get("/api/briefing", params={"symbol": "CL=F"})
                assert r.status_code == 200 and r.json()["symbol"] == "CL=F" and not r.json()["ready"]
                assert (await c.get("/api/briefing", params={"symbol": "a b"})).status_code == 422
        finally:
            await db.close()
    asyncio.run(go())
    assert models.clock_offset() == timedelta(0)


# ---- replay isolation (builder A): the briefing never reads what another replay computed ----
class _Replay:
    status = "running"

    def __init__(self, rid):
        self.id = rid


def test_briefing_ignores_rows_another_replay_wrote(tmp_path, monkeypatch):
    """Rows a replay stored in signals / region_stats / cargo are stamped with its id and read back only inside
    that replay: the live briefing and any other replay see the plain history (Donald, PR #20 thread)."""
    from tankerwatch import replay
    at(monkeypatch, TUESDAY)
    m = timedelta(minutes=1)

    async def seed(db):
        await fill(db, TUESDAY)                                   # the history (replay_id NULL)
        monkeypatch.setattr(replay, "_active", _Replay("rp-old"))  # what an earlier replay left behind, all newer
        await db.add_signal(Signal(ts=TUESDAY - m / 2, name=SIGNAL_NAME, value=-0.9, direction="short", strength=0.9,
                                   components={f: {"status": "ok", "contribution": -0.3} for f in FEATURES}))
        await db.add_region_stats([RegionStats(region="GLOBAL", ts=TUESDAY - m / 2, vessels=99, laden_bbl=9.9e6)])
        await db.add_cargo([CargoEstimate(mmsi=i, ts=TUESDAY - m / 2, cargo_bbl=5e7, confidence=0.9, state="laden") for i in (1, 2, 3)])
        monkeypatch.setattr(replay, "_active", None)

    out, s = brief(tmp_path, seed)
    assert out["ready"]
    assert s["signal"]["data"]["value"] == 0.4 and s["signal"]["data"]["direction"] == "long"
    assert s["regions"]["data"]["global"]["vessels"] == 3 and "replay_id" not in s["regions"]["data"]["global"]
    assert s["cargo"]["data"]["cargo_bbl"] == 3_000_000

    async def seed_and_enter(db):                                # the same file, read from inside rp-old
        await seed(db)
        monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
    out2, s2 = brief(tmp_path, seed_and_enter)
    monkeypatch.setattr(replay, "_active", None)
    assert s2["signal"]["data"]["value"] == -0.9 and s2["regions"]["data"]["global"]["vessels"] == 99
    assert s2["cargo"]["data"]["cargo_bbl"] == 150_000_000

    async def seed_and_enter_other(db):                          # a later replay starts from the history alone
        await seed(db)
        monkeypatch.setattr(replay, "_active", _Replay("rp-new"))
    out3, s3 = brief(tmp_path, seed_and_enter_other)
    monkeypatch.setattr(replay, "_active", None)
    assert s3["signal"]["data"]["value"] == 0.4 and s3["regions"]["data"]["global"]["vessels"] == 3
    assert s3["cargo"]["data"]["cargo_bbl"] == 3_000_000


def test_fallback_briefing_ignores_rows_another_replay_wrote(tmp_path, monkeypatch):
    from tankerwatch import replay
    from tankerwatch.analytics import briefing_fallback as fb
    monkeypatch.setitem(settings.data, "data_mode", "simulation")

    async def go():
        db = await Database(tmp_path / "fb.sqlite").connect()
        try:
            now = models.utcnow()
            await db.add_region_stats([RegionStats(region=r, ts=now - timedelta(minutes=5), vessels=3) for r in ("GLOBAL", "A")])
            monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
            await db.add_region_stats([RegionStats(region=r, ts=now - timedelta(minutes=1), vessels=9) for r in ("GLOBAL", "A", "B", "C")])
            monkeypatch.setattr(replay, "_active", None)
            plain = await fb.build(db, "USO")
            monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
            inside = await fb.build(db, "USO")
            monkeypatch.setattr(replay, "_active", None)
            return plain["sources"]["region_stats"], inside["sources"]["region_stats"]
        finally:
            await db.close()
    plain, inside = asyncio.run(go())
    assert plain["data"]["regions"] == 2 and plain["age_s"] >= 290
    assert inside["data"]["regions"] == 4 and inside["age_s"] < 120
