import asyncio
import json
import random
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from tankerwatch.analytics import voyages as vg
from tankerwatch.db import Database
from tankerwatch.models import CargoEstimate, Position, VesselClass, VesselStatic, utcnow

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
MMSI = 123456789


def port_of(lat, lon):
    """Alpha around 0E, Bravo around 10E, Charlie touching Bravo; all on the equator."""
    if abs(lat) > 0.3:
        return None
    return "Alpha" if abs(lon) < 0.3 else "Bravo" if 9.7 < lon <= 10.05 else "Charlie" if 10.05 < lon < 10.3 else None


def pos(h, lon, sog=0.0, lat=0.0, nav=None, t0=T0):
    return Position(mmsi=MMSI, ts=t0 + timedelta(hours=h), lat=lat, lon=lon, sog_kn=sog, nav_status=nav)


def stay(h0, h1, lon, sog=0.1, step=1.0, t0=T0, **kw):
    return [pos(h0 + i * step, lon, sog, t0=t0, **kw) for i in range(int((h1 - h0) / step) + 1)]


def sail(h0, h1, lon0, lon1, sog=12.0, t0=T0, **kw):
    """Hourly points strictly between the two ends."""
    return [pos(h, lon0 + (lon1 - lon0) * (h - h0) / (h1 - h0), sog, t0=t0, **kw) for h in range(h0 + 1, h1)]


def voyage(t0=T0):
    return stay(0, 24, 0, t0=t0) + sail(24, 74, 0, 10, t0=t0) + stay(74, 100, 10, t0=t0)


def est(h, bbl, state="laden", frac=0.9, t0=T0):
    return CargoEstimate(mmsi=MMSI, ts=t0 + timedelta(hours=h), cargo_bbl=bbl, state=state, laden_fraction=frac)


def ms(h, t0=T0):
    return round((t0 + timedelta(hours=h)).timestamp() * 1000)


def detect(points, cargo=(), ports=port_of):
    return vg.detect_legs(points, cargo, ports)


def spans(out):
    return [(s["port"], s["arrived"], s["departed"]) for s in out["stops"]]


def with_db(tmp_path, fn):
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()
        try:
            return await fn(db)
        finally:
            await db.close()
    return asyncio.run(go())


# ---- detect_legs ----
def test_two_port_voyage():
    out = detect(voyage())
    assert spans(out) == [("Alpha", ms(0), ms(24)), ("Bravo", ms(74), None)]
    (leg,) = out["legs"]
    assert (leg["from"], leg["to"], leg["departed"], leg["arrived"]) == ("Alpha", "Bravo", ms(24), ms(74))
    assert leg["distance_nm"] == pytest.approx(600.4, abs=0.5)
    assert leg["avg_speed_kn"] == pytest.approx(12.01, abs=0.02)
    assert leg["cargo_bbl"] is None and leg["state"] == "unknown"


def test_empty_and_single_point():
    assert detect([]) == {"stops": [], "legs": []}
    assert detect([pos(0, 0)]) == {"stops": [], "legs": []}


def test_unsorted_duplicates_and_naive_times():
    track = voyage()
    messy = track + [p.model_copy() for p in track[::3]]
    random.Random(1).shuffle(messy)
    assert detect(messy) == detect(track)
    assert detect([p.model_copy(update={"ts": p.ts.replace(tzinfo=None)}) for p in track]) == detect(track)


def test_stop_needs_six_hours():
    around = lambda n: sail(-10, 0, -2, 0) + stay(0, n, 0) + sail(n, n + 10, 0, 2)
    assert detect(around(5))["stops"] == []
    assert spans(detect(around(6))) == [("Alpha", ms(0), ms(6))]


def test_passing_a_port_at_speed_is_not_a_stop():
    out = detect(sail(0, 60, -6, 6))
    assert out["stops"] == []
    (leg,) = out["legs"]
    assert (leg["from"], leg["to"], leg["departed"], leg["arrived"]) == (None, None, None, None)


def test_nav_status_raises_the_speed_limit():
    assert detect(stay(0, 12, 0, sog=1.5))["stops"] == []
    assert len(detect(stay(0, 12, 0, sog=1.5, nav=1))["stops"]) == 1
    assert len(detect(stay(0, 12, 0, sog=1.5, nav=5))["stops"]) == 1
    assert detect(stay(0, 12, 0, sog=2.5, nav=5))["stops"] == []
    assert len(detect(stay(0, 12, 0, sog=102.3, nav=5))["stops"]) == 1  # speed not available


def test_brief_speed_spike_does_not_end_a_stop():
    track = stay(0, 8, 0)
    track[4].sog_kn = 9.0
    assert spans(detect(track)) == [("Alpha", ms(0), None)]
    track[-1].sog_kn = 9.0  # nor does one at the very end
    assert spans(detect(track)) == [("Alpha", ms(0), None)]
    for p in track[2:7]:
        p.sog_kn = 9.0
    assert detect(track)["stops"] == []


def test_lone_position_glitch_is_ignored():
    track = voyage()
    clean = detect(track)
    assert detect(track + [pos(3.5, 60), pos(50.5, -60, sog=12)]) == clean


def test_same_port_merges_only_over_a_short_gap():
    trip = lambda back: stay(0, 10, 0) + [pos(h, 0.25, 5) for h in range(11, back)] + stay(back, back + 10, 0)
    assert spans(detect(trip(18))) == [("Alpha", ms(0), None)]
    assert detect(trip(18))["legs"] == []
    assert spans(detect(trip(30))) == [("Alpha", ms(0), ms(10)), ("Alpha", ms(30), None)]


def test_unknown_place_stops_merge_when_near():
    pair = lambda lon: stay(0, 10, 5) + [pos(h, 5.05, 6) for h in range(11, 15)] + stay(15, 25, lon)
    assert spans(detect(pair(5.1))) == [(None, ms(0), None)]  # 6 nm
    assert len(detect(pair(5.3))["stops"]) == 2  # 18 nm


def test_neighbouring_ports_stay_separate():
    out = detect(stay(0, 10, 10.0) + stay(14, 24, 10.1))
    assert [s["port"] for s in out["stops"]] == ["Bravo", "Charlie"]
    assert [(leg["from"], leg["to"]) for leg in out["legs"]] == [("Bravo", "Charlie")]


def test_data_gaps():
    assert spans(detect([pos(0, 0), pos(72, 0.01)])) == [("Alpha", ms(0), None)]
    assert detect([pos(0, 0), pos(72, 10)])["stops"] == []
    assert detect([pos(0, 2), pos(72, 4)])["stops"] == []  # 120 nm at sea, slow enough to look like drift
    out = detect(stay(0, 10, 0) + stay(110, 120, 10))
    assert spans(out) == [("Alpha", ms(0), ms(10)), ("Bravo", ms(110), None)]


def test_zero_speed_feed_that_moves_is_not_a_stop():
    track = [pos(i / 20, 1 + i / 100, 0.0) for i in range(400)]  # 12 kn over ground, 0.6 nm per point
    assert detect(track)["stops"] == []


def test_stop_at_sea_does_not_split_the_voyage():
    track = stay(0, 10, 0) + sail(10, 35, 0, 5) + stay(35, 60, 5) + sail(60, 85, 5, 10) + stay(85, 95, 10)
    out = detect(track)
    assert [s["port"] for s in out["stops"]] == ["Alpha", None, "Bravo"]
    assert [(leg["from"], leg["to"]) for leg in out["legs"]] == [("Alpha", "Bravo")]


def test_jitter_while_stopped_adds_no_distance():
    rng = random.Random(2)
    wobble = [pos(35 + i / 10, 5 + rng.uniform(-.005, .005), 0.3, rng.uniform(-.005, .005)) for i in range(1000)]
    out = detect(stay(0, 10, 0) + sail(10, 35, 0, 5) + wobble + sail(135, 160, 5, 10) + stay(160, 170, 10))
    assert out["legs"][0]["distance_nm"] == pytest.approx(600.4, abs=3)


def test_open_ended_legs():
    out = detect(sail(-20, 0, -4, 0) + stay(0, 10, 0) + sail(10, 30, 0, 4))
    first, last = out["legs"]
    assert (first["from"], first["to"], first["departed"], first["arrived"]) == (None, "Alpha", None, ms(0))
    assert (last["from"], last["to"], last["departed"], last["arrived"]) == ("Alpha", None, ms(10), None)
    assert first["avg_speed_kn"] == pytest.approx(12, abs=0.1)


def test_antimeridian():
    west = [pos(20 + h, (179 + h * 0.2 + 180) % 360 - 180, 12) for h in range(1, 10)]
    out = detect(stay(0, 20, 179) + west + stay(30, 50, -179), ports=lambda lat, lon: "East" if lon > 0 else "West")
    assert out["legs"][0]["distance_nm"] == pytest.approx(120.1, abs=0.2)
    straddle = [pos(h, 179.99 if h % 2 else -179.99) for h in range(12)]
    (stop,) = detect(straddle, ports=lambda lat, lon: None)["stops"]
    assert abs(stop["lon"]) > 179.9


def test_leg_cargo_is_median_and_majority_of_known_estimates():
    cargo = [est(60, 9e9, "unknown"), est(50, 110), est(30, 100), est(40, 900, "partial"),
             est(2, 5, "ballast"), est(90, 5, "ballast")]
    (leg,) = detect(voyage(), cargo)["legs"]
    assert (leg["cargo_bbl"], leg["state"]) == (110, "laden")


def test_port_lookup_shapes(monkeypatch):
    out = detect(voyage(), ports=lambda lat, lon: (port_of(lat, lon), "export"))
    assert [s["port"] for s in out["stops"]] == ["Alpha", "Bravo"]
    name = "tankerwatch.analytics.regions"
    monkeypatch.setitem(sys.modules, name, None)  # makes the import raise ImportError
    assert [s["port"] for s in vg.detect_legs(voyage())["stops"]] == [None, None]
    monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(port_of=port_of))
    assert [s["port"] for s in vg.detect_legs(voyage())["stops"]] == ["Alpha", "Bravo"]


# ---- legs_payload ----
@pytest.fixture
def ports(monkeypatch):
    monkeypatch.setitem(sys.modules, "tankerwatch.analytics.regions", types.SimpleNamespace(port_of=port_of))


def test_payload(tmp_path, ports):
    t0 = utcnow() - timedelta(hours=101)

    async def go(db):
        assert await vg.legs_payload(db, MMSI) is None
        await db.add_positions(voyage(t0))
        assert (await vg.legs_payload(db, MMSI))["name"] == ""
        old = await vg.legs_payload(db, MMSI, hours=0.0001)
        assert old["points"] == old["stops"] == old["legs"] == []  # seen before, just not in this window
        await db.upsert_vessel(VesselStatic(mmsi=MMSI, name="TEST", vessel_class=VesselClass.VLCC))
        await db.upsert_vessel(VesselStatic(mmsi=1, name="QUIET"))
        assert (await vg.legs_payload(db, 1))["points"] == []
        await db.add_cargo([est(10, 100, frac=0.8, t0=t0), est(12, 0, "unknown", 0.0, t0=t0)])
        return await vg.legs_payload(db, MMSI)
    out = with_db(tmp_path, go)
    json.dumps(out, allow_nan=False)
    assert set(out) == {"mmsi", "name", "vessel_class", "hours", "stops", "legs", "points"}
    assert (out["name"], out["vessel_class"], out["hours"]) == ("TEST", "VLCC", 720)
    assert [(leg["from"], leg["to"]) for leg in out["legs"]] == [("Alpha", "Bravo")]
    frac = {round((p["t"] - ms(0, t0)) / 3.6e6): p["laden_fraction"] for p in out["points"]}
    assert (frac[9], frac[10], frac[12], frac[82], frac[83]) == (None, 0.8, 0.8, 0.8, None)


def test_legs_stop_at_the_replay_clock(tmp_path, ports, monkeypatch):
    """During a replay the stored rows run past the clock; none of them may show."""
    t0 = utcnow() - timedelta(hours=101)
    clock = t0 + timedelta(hours=50)
    monkeypatch.setattr(vg, "read_cap", lambda: clock)

    async def go(db):
        await db.add_positions(voyage(t0))
        return await vg.legs_payload(db, MMSI)
    out = with_db(tmp_path, go)
    assert out["points"] and max(p["t"] for p in out["points"]) <= clock.timestamp() * 1000
    assert not [leg for leg in out["legs"] if leg["to"] == "Bravo"]


def test_long_dense_track_keeps_newest_rows(tmp_path, ports):
    n = vg.MAX_ROWS + 5000
    t0 = utcnow() - timedelta(minutes=n)
    sailed = 50 * 60  # the last 60 h: 50 h to Bravo, then 10 h alongside

    def at(i):
        k = i - (n - 3600)
        return (0.0, 0.1) if k <= 0 else (10 * k / sailed, 12.0) if k < sailed else (10.0, 0.1)

    async def go(db):
        await db.add_positions([pos(i / 60, *at(i), t0=t0) for i in range(n)])
        await db.add_cargo([est(i / 60, 200 if i > n - 3600 else 0, "laden" if i > n - 3600 else "ballast",
                                0.9 if i > n - 3600 else 0.1, t0=t0) for i in range(n)])
        rows = await vg._rows(db, "positions", MMSI, "")
        return len(rows), await vg.legs_payload(db, MMSI)
    rows, out = with_db(tmp_path, go)
    assert rows <= vg.MAX_ROWS
    assert len(out["points"]) == vg.MAX_POINTS
    assert (out["points"][0]["t"], out["points"][-1]["t"]) == (ms(0, t0), ms((n - 1) / 60, t0))
    assert out["points"][-1]["laden_fraction"] == 0.9
    times = [p["t"] for p in out["points"]]
    assert times == sorted(set(times))
    (leg,) = out["legs"]
    assert (leg["from"], leg["to"], leg["cargo_bbl"], leg["state"]) == ("Alpha", "Bravo", 200, "laden")
