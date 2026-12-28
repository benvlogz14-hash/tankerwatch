import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from tankerwatch.analytics import compare as cp
from tankerwatch.config import settings
from tankerwatch.db import Database
from tankerwatch.models import PricePoint, RegionStats, Signal, utcnow


@pytest.fixture(autouse=True)
def sim_mode():
    old = settings.data
    settings.data = {**old, "data_mode": "simulation"}
    yield
    settings.data = old


def with_db(tmp_path, fn):
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()
        try:
            return await fn(db)
        finally:
            await db.close()
    return asyncio.run(go())


def day(back):
    return (utcnow().date() - timedelta(days=back)).isoformat()


def at(back, hour, minute=0):
    return datetime.combine(utcnow().date() - timedelta(days=back), datetime.min.time(), timezone.utc) + timedelta(hours=hour, minutes=minute)


async def seed(db, days=30, world=False):
    """Two regions, two samples per hour at 06:00 and 18:00. Oil falls every 5th day, and laden bbl is higher then."""
    stats, prices, close = [], [], 70.0
    for back in range(days, 0, -1):
        bad = back % 5 == 0
        close *= 0.96 if bad else 1.002 + back * 1e-5
        prices.append(PricePoint(symbol="CL=F", ts=at(back, 20), close=close, source="sim:1d"))
        for hour in (6, 18):
            for minute in (0, 30):
                base = (130.0 if bad else 100.0) + back % 3 + (hour == 18)
                for region, share, speed, n in (("Persian Gulf", 0.75, 12.0, 30), ("North Sea", 0.25, 14.0, 10)):
                    stats.append(RegionStats(region=region, ts=at(back, hour, minute), vessels=n * 2, laden_vessels=n,
                                             laden_bbl=base * share, avg_laden_speed_kn=speed))
                if world:
                    stats.append(RegionStats(region="GLOBAL", ts=at(back, hour, minute), vessels=80, laden_vessels=40,
                                             laden_bbl=base, avg_laden_speed_kn=12.5))
    await db.add_region_stats(stats)
    await db.add_prices(prices)


@pytest.mark.parametrize("a,b,p", [  # reference values from scipy.stats.ttest_ind(equal_var=False)
    ([1, 2, 3, 4, 5], [2, 3, 4, 5, 9], 0.2937254912355014),
    ([10.1, 10.2, 9.9, 10.0, 10.3, 9.8], [12, 14, 11.5], 0.08353729068743243),
    ([5, 5.1, 4.9, 5.2] * 10, [5.05, 5.15, 4.95, 5.3] * 8, 0.03705488285448627),
])
def test_welch_matches_scipy(a, b, p):
    assert cp.welch_p(a, b) == pytest.approx(p, rel=1e-9)
    assert cp.welch_p(b, a) == pytest.approx(p, rel=1e-9)


def test_welch_undefined():
    assert cp.welch_p([1], [1, 2]) is None
    assert cp.welch_p([1, 1], [1, 1]) is None
    assert cp.welch_p([1, 1], [2, 2]) == 0.0  # as SciPy
    flat = {"name": "a", "n": 20, "mean": 1, "std": 0.0}
    assert "fixed gap" in cp._verdict(flat, {**flat, "name": "b", "mean": 2}, 0.0)


def test_auto_labels():
    r = {f"2026-01-{i:02d}": float(i) for i in range(1, 11)}
    lab = cp.auto_labels(r)
    assert [d[-2:] for d in lab if lab[d] == "down day"] == ["01", "02"]
    assert [d[-2:] for d in lab if lab[d] == "up day"] == ["09", "10"]
    assert set(cp.auto_labels({"2026-01-01": 1.0}).values()) == {"normal"}
    assert cp.auto_labels({"a": -3.0, "b": 1.0}, "threshold", 2) == {"a": "big move", "b": "normal"}
    with pytest.raises(ValueError):
        cp.auto_labels(r, "nope")


@pytest.mark.parametrize("world", [False, True])
def test_metric_series_sums_regions_once(tmp_path, world):
    async def go(db):
        await seed(db, 3, world)
        laden = await cp.metric_series(db, "laden_bbl", 10)
        assert laden[day(1)] == {360: pytest.approx(101), 1080: pytest.approx(102)}
        assert (await cp.metric_series(db, "vessels", 10))[day(1)][360] == 80
        assert (await cp.metric_series(db, "laden_speed", 10))[day(1)][360] == pytest.approx(12.5)
        fine = await cp.metric_series(db, "laden_bbl", 10, cp._TEN_MIN)
        assert sorted(fine[day(1)]) == [360, 390, 1080, 1110]
    with_db(tmp_path, go)


def test_aircraft_and_signal_series(tmp_path):
    async def go(db):
        await db.record_aircraft_count(at(1, 5), 100)
        await db.record_aircraft_count(at(1, 5, 30), 200)
        await db.record_aircraft_count(at(40, 5), 999)
        await db.add_signal(Signal(ts=at(1, 9), name="composite", value=-0.4))
        assert await cp.metric_series(db, "aircraft", 10) == {day(1): {300: 150}}
        assert await cp.metric_series(db, "signal", 10) == {day(1): {540: -0.4}}
    with_db(tmp_path, go)


def test_compare_by_oil_move(tmp_path):
    async def go(db):
        await seed(db)
        out = await cp.compare_cohorts(db, "laden_bbl", ["normal", "down day"])
        normal, down = out["cohorts"]
        assert down["n"] == 5 and all((datetime.fromisoformat(d).date() - utcnow().date()).days % 5 == 0 for d in down["dates"])
        assert down["mean"] > normal["mean"] + 25
        minute, mean, lo, hi, n = down["profile"][0]
        assert minute == 360 and n == 5 and lo <= mean <= hi
        assert out["tests"][0]["p"] < 0.001 and "higher" in out["tests"][0]["text"] and "Few days" in out["tests"][0]["text"]
        assert out["available"] == ["down day", "normal", "up day"]
    with_db(tmp_path, go)


def test_compare_by_tag_and_untag(tmp_path):
    async def go(db):
        await seed(db)
        for back in (5, 10, 15):
            await cp.set_tag(db, day(back), "  bad   day ")
        out = await cp.compare_cohorts(db, "laden_bbl", [cp.UNTAGGED, "bad day"], group="tags")
        assert [c["n"] for c in out["cohorts"]] == [27, 3]
        await cp.set_tag(db, day(5), "")
        assert set(await cp.get_tags(db)) == {day(10), day(15)}
        for d, t in (("nope", "x"), (day(1), "a,b"), (day(1), "Untagged"), (day(1), "x" * 41)):
            with pytest.raises(ValueError):
                await cp.set_tag(db, d, t)
    with_db(tmp_path, go)


def test_day_vs_day_and_list(tmp_path):
    async def go(db):
        await seed(db)
        await cp.set_tag(db, day(2), "OPEC meeting")
        out = await cp.compare_days(db, "laden_bbl", [day(2), day(5)])
        assert [d["date"] for d in out["days"]] == [day(2), day(5)]
        assert len(out["days"][0]["points"]) == 4 and out["days"][0]["mean_vessels"] == 80
        assert out["days"][1]["return_pct"] == pytest.approx(-4)
        with pytest.raises(ValueError):
            await cp.compare_days(db, "laden_bbl", [day(2)])
        days = await cp.list_days(db)
        assert days[0]["date"] == day(1) and days[1]["tag"] == "OPEC meeting" and days[4]["auto"] == "down day"
        assert days[-1]["return_pct"] is None  # nothing before it to compare with
    with_db(tmp_path, go)


def test_unfinished_today_is_left_out(tmp_path):
    async def go(db):
        await seed(db)
        await db.add_region_stats([RegionStats(region="North Sea", ts=at(0, 0), vessels=1, laden_vessels=1, laden_bbl=9e9)])
        await cp.set_tag(db, day(0), "bad day")
        await cp.set_tag(db, day(5), "bad day")
        out = await cp.compare_cohorts(db, "laden_bbl", ["bad day"], group="tags")
        assert out["cohorts"][0]["dates"] == [day(5)] and out["excluded_today"]
        assert [d["partial"] for d in await cp.list_days(db)][:2] == [True, False]
        assert (await cp.compare_days(db, "laden_bbl", [day(0), day(5)]))["days"][0]["partial"]
    with_db(tmp_path, go)


def test_signal_changes_are_absolute(tmp_path):
    async def go(db):
        for back in range(1, 15):
            await db.add_signal(Signal(ts=at(back, 9), name="composite", value=0.0 if back > 7 else -0.5))
        for back in (1, 2):
            await cp.set_tag(db, day(back), "bad day")
        out = await cp.compare_cohorts(db, "signal", [cp.UNTAGGED, "bad day"], group="tags")
        assert out["cohorts"][1]["change_7d"] == pytest.approx(-0.5) and out["change_unit"] == ""
        assert out["tests"][0]["diff_pct"] is None
    with_db(tmp_path, go)


def test_empty_database(tmp_path):
    async def go(db):
        assert await cp.list_days(db) == []
        for metric in cp.METRICS:
            out = await cp.compare_cohorts(db, metric, ["normal", "down day"])
            assert [c["n"] for c in out["cohorts"]] == [0, 0] and out["tests"] == []
        assert (await cp.compare_days(db, "signal", [day(1), day(2)]))["days"][0]["points"] == []
    with_db(tmp_path, go)


def test_routes(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from tankerwatch import api_compare, api_markets, db as dbmod
    monkeypatch.setattr(dbmod, "_db", None)
    monkeypatch.setattr(settings, "path", tmp_path / "config.yaml")
    settings.data = {**settings.data, "app": {**settings.data["app"], "data_dir": str(tmp_path)},
                     "connectors": {**settings.data["connectors"], "prices": {"symbols": ["CL=F", "XOM"]}}}
    monkeypatch.setattr(settings, "save", lambda u: settings.data["connectors"].update(u["connectors"]))
    app = FastAPI()
    app.include_router(api_markets.router)
    app.include_router(api_compare.router)
    with TestClient(app) as c:
        assert [q["symbol"] for q in c.get("/api/markets/watchlist").json()] == ["CL=F", "XOM"]
        assert c.get("/api/markets/prices", params={"symbol": "xom", "range": "1w"}).json()["interval"] == "5m"
        assert c.get("/api/markets/prices", params={"symbol": "XOM", "range": "9y"}).status_code == 422
        assert c.get("/api/prices").status_code == 404  # that path belongs to api.py
        assert c.put("/api/markets/watchlist", json={"symbols": ["bad ticker"]}).status_code == 422
        assert [q["symbol"] for q in c.put("/api/markets/watchlist", json={"symbols": ["fro"]}).json()] == ["FRO"]
        assert c.put("/api/compare/tag", json={"date": day(1), "tag": "bad day"}).json()["tag"] == "bad day"
        assert c.put("/api/compare/tag", json={"date": "x", "tag": "bad day"}).status_code == 422
        assert any(d["tag"] == "bad day" for d in c.get("/api/compare/days").json())
        assert c.get("/api/compare", params={"metric": "laden_bbl", "cohorts": "normal,down day"}).json()["mode"] == "cohort"
        assert c.get("/api/compare", params={"mode": "days", "dates": f"{day(1)},{day(2)}"}).json()["mode"] == "days"
        assert c.get("/api/compare", params={"metric": "nope"}).status_code == 422
        c.portal.call(dbmod._db.close)


def test_replay_clock_hides_the_rest_of_the_day(tmp_path):
    """docs/REPLAY.md "Leak check": during a replay the clock's own day is cut at the clock, every span, every metric."""
    from tankerwatch.models import set_clock_offset

    async def go(db):
        base = datetime.combine(utcnow().date() - timedelta(days=3), datetime.min.time(), timezone.utc)
        stats, sigs = [], []
        for hour in range(24):
            ts = base + timedelta(hours=hour)
            stats.append(RegionStats(region="Persian Gulf", ts=ts, vessels=20, laden_vessels=10, laden_bbl=100 + hour, avg_laden_speed_kn=12.0))
            sigs.append(Signal(ts=ts, name="tw", value=float(hour), direction="flat"))
            await db.set_kv(f"aircount:{ts.isoformat()}", str(hour))
        await db.add_region_stats(stats)
        for sig in sigs:
            await db.add_signal(sig)
        noon = base + timedelta(hours=12)
        try:
            set_clock_offset(noon - datetime.now(timezone.utc))
            day_key = base.date().isoformat()
            for metric in ("laden_bbl", "signal", "aircraft", "vessels"):
                series = await cp.metric_series(db, metric, 60)
                assert set(series) == {day_key}, metric
                assert max(series[day_key]) == 12 * 60, (metric, sorted(series[day_key]))   # the bucket at the clock stays in
            picked = await cp.compare_days(db, "laden_bbl", [day_key, (base - timedelta(days=1)).date().isoformat()])
            assert max(m for m, _ in picked["days"][0]["points"]) == 12 * 60
            assert all(d["date"] <= day_key for d in await cp.list_days(db, 60))
            assert await cp.latest_signal_name(db) == "tw"
        finally:
            set_clock_offset(None)
        # back on the wall clock the whole day is there again
        assert len((await cp.metric_series(db, "laden_bbl", 60))[day_key]) == 24
    with_db(tmp_path, go)


# ---- replay isolation (builder A) ----
class _Replay:
    status = "running"

    def __init__(self, rid):
        self.id = rid


def test_compare_and_markets_ignore_rows_another_replay_wrote(tmp_path, monkeypatch):
    """region_stats / signals rows stamped with another replay's id are invisible to the Compare screen's buckets and
    to the Markets screen's signal name and bands; inside that replay they are part of the picture."""
    from tankerwatch import replay
    from tankerwatch.analytics import markets as mk

    async def go(db):
        await db.add_region_stats([RegionStats(region="GLOBAL", ts=at(1, 6), vessels=80, laden_vessels=40, laden_bbl=100.0)])
        await db.add_signal(Signal(ts=at(1, 9), name="composite", value=-0.4, direction="short"))
        monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
        await db.add_region_stats([RegionStats(region="GLOBAL", ts=at(1, 7), vessels=80, laden_vessels=40, laden_bbl=900.0)])
        await db.add_signal(Signal(ts=at(1, 9, 30), name="composite", value=0.9, direction="long"))
        await db.add_signal(Signal(ts=at(1, 10), name="other", value=0.1, direction="long"))
        monkeypatch.setattr(replay, "_active", None)

        async def picture():
            laden = await cp.metric_series(db, "laden_bbl", 10)
            sig = await cp.metric_series(db, "signal", 10)
            name = await mk.latest_signal_name(db)
            bands = await mk.signal_bands(db, int(at(2, 0).timestamp() * 1000), int(at(0, 0).timestamp() * 1000))
            return laden, sig, name, [b["direction"] for b in bands]

        assert await picture() == ({day(1): {360: 100.0}}, {day(1): {540: -0.4}}, "composite", ["short"])
        monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
        laden, sig, name, bands = await picture()
        monkeypatch.setattr(replay, "_active", None)
        assert laden == {day(1): {360: 100.0, 420: 900.0}} and name == "other"
        assert sig == {day(1): {600: 0.1}}          # the newest name is 'other' inside rp-old, so its series is read
        monkeypatch.setattr(replay, "_active", _Replay("rp-new"))
        fresh = await picture()
        monkeypatch.setattr(replay, "_active", None)
        assert fresh == ({day(1): {360: 100.0}}, {day(1): {540: -0.4}}, "composite", ["short"])
    with_db(tmp_path, go)
