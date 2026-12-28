"""Offline tests for the flights / prices / weather connectors (no network, no API keys)."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Point the app at a throw-away data dir BEFORE importing tankerwatch (config creates it on import).
_TMP = tempfile.mkdtemp(prefix="tw-feeds-")
os.environ["TW_APP__DATA_DIR"] = _TMP
os.environ["TW_CONFIG"] = str(Path(_TMP) / "no-such-config.yaml")

import pytest  # noqa: E402

from tankerwatch.config import settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.ingest import flights, prices, weather  # noqa: E402
from tankerwatch.ingest.flights import FlightsConnector, RequestMeter, dedupe_aircraft, parse_adsblol, parse_opensky_states  # noqa: E402
from tankerwatch.ingest.prices import PricesConnector, latest_per_symbol, parse_alphavantage, parse_eia, parse_yahoo_chart  # noqa: E402
from tankerwatch.ingest.weather import (WeatherConnector, get_conditions, merge_grid, parse_forecast, parse_marine,  # noqa: E402
                                        sea_state_factor, set_latest)
from tankerwatch.models import Aircraft, PricePoint  # noqa: E402

NOW = datetime(2026, 12, 27, 12, 30, tzinfo=timezone.utc)
EPOCH = int(NOW.timestamp())


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def db(tmp_path):
    async def _mk():
        return await Database(tmp_path / "t.sqlite").connect()
    d = run(_mk())
    yield d
    run(d.close())


# ------------------------------------------------------------------------------------ fixtures

OPENSKY_FIXTURE = {
    "time": EPOCH,
    "states": [
        # icao24, callsign, country, time_pos, last_contact, lon, lat, baro_alt, on_ground, velocity, track, vrate, sensors, geo_alt, squawk, spi, src
        ["4b1805", "SWR123  ", "Switzerland", EPOCH - 5, EPOCH - 2, 8.55, 47.46, 10972.8, False, 231.5, 274.2, 0.0, None, 11277.6, "1000", False, 0],
        ["a1b2c3", "UAL1    ", "United States", EPOCH - 9, EPOCH - 1, -73.78, 40.64, None, True, 4.1, 90.0, None, None, None, None, False, 0],
        ["ffffff", None, "Nowhere", None, EPOCH, None, None, 0.0, False, None, None, None, None, None, None, False, 0],  # no position -> skipped
        ["badrow"],  # malformed -> skipped
    ],
}

ADSBLOL_FIXTURE = {
    "ac": [
        {"hex": "4B1805", "flight": "SWR123  ", "lat": 47.47, "lon": 8.56, "alt_baro": 36000, "gs": 450.0, "track": 275.0},
        {"hex": "abc123", "flight": "DLH9  ", "lat": 50.04, "lon": 8.57, "alt_baro": "ground", "gs": 12.0, "track": 70.0},
        {"hex": "noloc1", "flight": "XXX"},  # no lat/lon -> skipped
    ],
    "now": (EPOCH + 30) * 1000,
    "total": 3,
}

YAHOO_FIXTURE = {
    "chart": {
        "result": [{
            "meta": {"symbol": "CL=F", "currency": "USD"},
            "timestamp": [EPOCH - 3 * 86400, EPOCH - 2 * 86400, EPOCH - 86400, EPOCH],
            "indicators": {"quote": [{
                "open": [70.1, 70.9, None, 71.8],
                "high": [71.0, 71.5, None, 72.3],
                "low": [69.8, 70.2, None, 71.0],
                "close": [70.8, 71.2, None, 72.05],
                "volume": [250000, 260000, None, 180000],
            }]},
        }],
        "error": None,
    }
}

EIA_SPOT_FIXTURE = {
    "response": {
        "total": "4",
        "data": [
            {"period": "2026-12-24", "series": "RWTC", "value": 71.55, "units": "$/BBL"},
            {"period": "2026-12-23", "series": "RWTC", "value": "70.9", "units": "$/BBL"},
            {"period": "2026-12-24", "series": "RBRTE", "value": 75.1, "units": "$/BBL"},
            {"period": "2026-12-23", "series": "RBRTE", "value": None, "units": "$/BBL"},
        ],
    }
}

EIA_STOCKS_FIXTURE = {
    "response": {"data": [
        {"period": "2026-12-19", "series": "WCRSTUS1", "value": 420123, "units": "MBBL"},
        {"period": "2026-12-12", "series": "WCRSTUS1", "value": 418900, "units": "MBBL"},
    ]}
}

ALPHAVANTAGE_FIXTURE = {
    "name": "Crude Oil Prices WTI", "interval": "daily", "unit": "dollars per barrel",
    "data": [{"date": "2026-12-24", "value": "71.6"}, {"date": "2026-12-23", "value": "."}, {"date": "2026-12-22", "value": "70.2"}],
}


def _hours(n: int) -> list[str]:
    base = NOW.replace(hour=0, minute=0)
    return [(base + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(n)]


def marine_fixture() -> list[dict]:
    out = []
    for i, (name, lat, lon) in enumerate(weather.SAMPLE_POINTS):
        wave = [round(0.5 + 0.25 * i + 0.01 * h, 2) for h in range(24)]
        out.append({"latitude": lat, "longitude": lon, "hourly_units": {"wave_height": "m"},
                    "hourly": {"time": _hours(24), "wave_height": wave, "wind_wave_height": [w * 0.6 for w in wave]}})
    return out


def forecast_fixture(unit: str = "m/s") -> list[dict]:
    out = []
    for i, (name, lat, lon) in enumerate(weather.SAMPLE_POINTS):
        wind = [5.0 + i for _ in range(24)]
        if unit == "km/h":
            wind = [w * 3.6 for w in wind]
        out.append({"latitude": lat, "longitude": lon, "hourly_units": {"wind_speed_10m": unit},
                    "hourly": {"time": _hours(24), "wind_speed_10m": wind}})
    return out


# ------------------------------------------------------------------------------------ RequestMeter

def test_request_meter_budget_and_window():
    m = RequestMeter(daily_budget=100)
    t0 = 1_000_000.0
    for _ in range(3):
        m.hit(now=t0)
    assert m.per_day(now=t0) == 3 and m.total == 3 and m.remaining(now=t0) == 97
    assert m.per_day(now=t0 + 86401) == 0  # rolled out of the 24 h window
    m.hit(99, now=t0 + 86402)
    assert not m.exhausted(now=t0 + 86402) and m.remaining(now=t0 + 86402) == 1
    m.hit(now=t0 + 86403)
    assert m.exhausted(now=t0 + 86403) and m.total == 103
    assert RequestMeter(daily_budget=None).remaining() is None and "req/day" in m.summary()


# ------------------------------------------------------------------------------------ flights

def test_parse_opensky_states():
    rows = parse_opensky_states(OPENSKY_FIXTURE)
    assert len(rows) == 2
    a = {r.icao24: r for r in rows}
    swr = a["4b1805"]
    assert isinstance(swr, Aircraft)
    assert swr.callsign == "SWR123" and swr.lat == 47.46 and swr.lon == 8.55
    assert swr.alt_m == pytest.approx(10972.8) and swr.velocity_ms == 231.5 and swr.heading_deg == 274.2
    assert swr.on_ground is False and swr.source == "opensky"
    assert swr.ts == datetime.fromtimestamp(EPOCH - 5, tz=timezone.utc)  # time_position preferred
    ual = a["a1b2c3"]
    assert ual.on_ground is True and ual.alt_m is None and ual.callsign == "UAL1"


def test_parse_adsblol_units_and_ground():
    rows = parse_adsblol(ADSBLOL_FIXTURE)
    assert len(rows) == 2
    a = {r.icao24: r for r in rows}
    swr = a["4b1805"]  # hex lower-cased
    assert swr.alt_m == pytest.approx(36000 * 0.3048, rel=1e-3)
    assert swr.velocity_ms == pytest.approx(450 * 0.514444, rel=1e-3)
    assert swr.heading_deg == 275.0 and swr.source == "adsblol" and swr.callsign == "SWR123"
    assert swr.ts == datetime.fromtimestamp(EPOCH + 30, tz=timezone.utc)
    dlh = a["abc123"]
    assert dlh.on_ground is True and dlh.alt_m is None


def test_dedupe_keeps_newest():
    rows = parse_opensky_states(OPENSKY_FIXTURE) + parse_adsblol(ADSBLOL_FIXTURE)
    merged = dedupe_aircraft(rows)
    by = {r.icao24: r for r in merged}
    assert len(merged) == 3
    assert by["4b1805"].source == "adsblol"  # newer timestamp wins


def test_flights_poll_persists_and_publishes(db, monkeypatch):
    from tankerwatch.bus import bus

    conn = FlightsConnector()
    monkeypatch.setitem(settings.data["connectors"]["flights"], "sources", ["opensky", "adsblol"])
    monkeypatch.setitem(settings.data["connectors"]["flights"], "adsblol_points", [[47.0, 8.0], [50.0, 8.5]])
    calls: list[str] = []

    async def fake_get(client, url, *, headers=None, params=None, meter=None):
        calls.append(url)
        conn.requests.hit()
        if meter is not None:
            meter.hit()
        if url.startswith(flights.OPENSKY_STATES_URL):
            assert not headers or "Authorization" not in headers  # anonymous: no key configured
            return OPENSKY_FIXTURE
        if url.startswith("https://api.adsb.lol/v2/point/"):
            assert url.endswith("/250")
            return ADSBLOL_FIXTURE
        raise AssertionError(url)

    monkeypatch.setattr(conn, "_get_json", fake_get)
    published: list = []
    unsub = bus.subscribe("aircraft", lambda t, d: published.append(d))

    async def go():
        merged = await conn.poll(client=object(), db=db)  # client unused by fake
        merged2 = await conn.poll(client=object(), db=db)  # opensky throttled -> only adsblol
        return merged, merged2, await db.list_aircraft(max_age_minutes=10**9), await db.aircraft_count_history()

    try:
        merged, merged2, stored, counts = run(go())
    finally:
        unsub()
    assert len(merged) == 3 and len(stored) == 3
    assert sum(1 for c in calls if c.startswith(flights.OPENSKY_STATES_URL)) == 1  # 300 s anonymous interval honoured
    assert sum(1 for c in calls if "adsb.lol" in c) == 4
    assert len(merged2) == 2
    assert counts and counts[-1][1] == 2 and counts[0][1] == 3
    assert published and len(published[0]) == 3
    assert conn.status.state == "live" and "req/day" in conn.status.detail and "opensky[anon]" in conn.status.detail
    assert conn.requests.total == 5
    assert conn.opensky_interval() == flights.OPENSKY_ANON_INTERVAL_S


def test_flights_opensky_interval_with_keys(monkeypatch):
    conn = FlightsConnector()
    monkeypatch.setitem(settings.data["keys"], "opensky_client_id", "id")
    monkeypatch.setitem(settings.data["keys"], "opensky_client_secret", "secret")
    assert conn.opensky_authenticated() and conn.opensky_interval() == flights.OPENSKY_AUTH_INTERVAL_S
    assert conn.key_present() is True  # anonymous is still fine
    assert FlightsConnector.name == "flights" and FlightsConnector.kind == "flights"
    assert FlightsConnector.requires_key is False and FlightsConnector.monthly_cost_usd == 0
    assert flights.CONNECTOR_CLASS is FlightsConnector
    assert len(flights.DEFAULT_HUBS) >= 12


# ------------------------------------------------------------------------------------ prices

def test_parse_yahoo_chart():
    rows = parse_yahoo_chart(YAHOO_FIXTURE)
    assert len(rows) == 3  # null close skipped
    assert all(isinstance(r, PricePoint) and r.symbol == "CL=F" and r.source == "yahoo" for r in rows)
    assert rows[0].ts < rows[-1].ts
    last = rows[-1]
    assert last.close == 72.05 and last.open == 71.8 and last.high == 72.3 and last.low == 71.0 and last.volume == 180000
    assert last.ts == NOW
    assert parse_yahoo_chart({"chart": {"result": None, "error": None}}) == []
    with pytest.raises(ValueError):
        parse_yahoo_chart({"chart": {"result": None, "error": {"code": "Not Found"}}})


def test_parse_eia_spot_and_stocks():
    spot = parse_eia(EIA_SPOT_FIXTURE, prices.EIA_SPOT_SERIES)
    assert {p.symbol for p in spot} == {"WTI_SPOT", "BRENT_SPOT"}
    assert len(spot) == 3  # null value skipped, string value parsed
    wti = [p for p in spot if p.symbol == "WTI_SPOT"]
    assert wti[-1].close == 71.55 and wti[-1].ts == datetime(2026, 12, 24, tzinfo=timezone.utc) and wti[0].close == 70.9
    stocks = parse_eia(EIA_STOCKS_FIXTURE, prices.EIA_STOCK_SERIES)
    assert [p.symbol for p in stocks] == ["US_CRUDE_STOCKS_KBBL"] * 2
    assert stocks[-1].close == 420123 and stocks[-1].source == "eia"


def test_parse_alphavantage_and_quota():
    rows = parse_alphavantage(ALPHAVANTAGE_FIXTURE, "WTI_SPOT")
    assert [p.close for p in rows] == [70.2, 71.6]  # '.' skipped, oldest first
    assert rows[0].symbol == "WTI_SPOT" and rows[0].source == "alphavantage"
    with pytest.raises(RuntimeError):
        parse_alphavantage({"Information": "Thank you for using Alpha Vantage! 25 requests/day"}, "WTI_SPOT")


def test_yahoo_range_mapping():
    assert prices.yahoo_range_for_days(5) == "5d"
    assert prices.yahoo_range_for_days(60) == "3mo"
    assert prices.yahoo_range_for_days(365) == "1y"
    assert prices.yahoo_range_for_days(3000) == "10y"


def test_prices_poll_stores_and_publishes(db, monkeypatch):
    from tankerwatch.bus import bus

    conn = PricesConnector()
    monkeypatch.setitem(settings.data["connectors"]["prices"], "symbols", ["CL=F", "BZ=F"])
    monkeypatch.setitem(settings.data["keys"], "eia", "EIAKEY")
    monkeypatch.setitem(settings.data["keys"], "alphavantage", "AVKEY")
    calls: list[tuple[str, dict]] = []

    def _params(params):
        if isinstance(params, list):
            d: dict = {}
            for k, v in params:
                d.setdefault(k, []).append(v) if k.endswith("[]") else d.__setitem__(k, v)
            return d
        return dict(params or {})

    async def fake_get(client, url, *, params=None, headers=None, meter=None):
        p = _params(params)
        calls.append((url, p))
        conn.requests.hit()
        if meter is not None:
            meter.hit()
        if url.startswith("https://query1.finance.yahoo.com/v8/finance/chart/"):
            sym = url.rsplit("/", 1)[1]
            assert p["range"] in ("1y", "1d") and p["interval"] in ("1d", "5m")
            fx = json.loads(json.dumps(YAHOO_FIXTURE))
            fx["chart"]["result"][0]["meta"]["symbol"] = sym
            if sym == "BZ=F":
                fx["chart"]["result"][0]["indicators"]["quote"][0]["close"] = [74.0, 74.5, None, 75.25]
            return fx
        if url == prices.EIA_SPOT_URL:
            assert p["api_key"] == "EIAKEY" and p["frequency"] == "daily" and set(p["facets[series][]"]) == {"RWTC", "RBRTE"}
            return EIA_SPOT_FIXTURE
        if url == prices.EIA_STOCKS_URL:
            assert p["frequency"] == "weekly" and p["facets[series][]"] == ["WCRSTUS1"]
            return EIA_STOCKS_FIXTURE
        if url == prices.ALPHAVANTAGE_URL:
            assert p["apikey"] == "AVKEY" and p["function"] in ("WTI", "BRENT")
            return ALPHAVANTAGE_FIXTURE
        raise AssertionError(url)

    monkeypatch.setattr(conn, "_get_json", fake_get)
    published: list[PricePoint] = []
    unsub = bus.subscribe("price", lambda t, d: published.append(d))

    async def go():
        latest = await conn.poll(client=object(), db=db)
        latest2 = await conn.poll(client=object(), db=db)
        return latest, latest2, await db.prices("CL=F"), await db.latest_price("BZ=F"), await db.prices("US_CRUDE_STOCKS_KBBL")

    try:
        latest, latest2, cl, bz, stocks = run(go())
    finally:
        unsub()
    assert set(latest) == {"CL=F", "BZ=F", "WTI_SPOT", "BRENT_SPOT", "US_CRUDE_STOCKS_KBBL"}
    assert latest["CL=F"].close == 72.05 and bz.close == 75.25
    daily = [p for p in cl if p.source == "yahoo:1d"]
    assert len(cl) == 6 and len(daily) == 3 and len(stocks) == 2          # 1d bars no longer share a key with the 5m bars
    assert all((p.ts.hour, p.ts.minute, p.ts.second) == (23, 59, 59) for p in daily)   # finding 4a: end-of-day stamps
    assert latest["WTI_SPOT"].ts == datetime(2026, 12, 24, tzinfo=timezone.utc)
    assert {p.symbol for p in published} >= {"CL=F", "BZ=F", "WTI_SPOT"}
    # second poll: history already done -> only 5m calls; EIA / AV throttled by refresh windows
    yahoo_calls = [c for c in calls if "yahoo" in c[0]]
    assert len(yahoo_calls) == 4 + 2
    assert sum(1 for c in calls if c[0] == prices.ALPHAVANTAGE_URL) == 2
    assert sum(1 for c in calls if c[0].startswith("https://api.eia.gov")) == 2
    assert set(latest2) == {"CL=F", "BZ=F"}
    assert conn.status.state == "live" and "req/day" in conn.status.detail and "alphavantage" in conn.status.detail
    assert conn.alphavantage_meter.per_day() == 2


def test_prices_yahoo_failure_falls_back_to_yfinance(monkeypatch):
    conn = PricesConnector()

    async def boom(*a, **k):
        raise RuntimeError("blocked")

    async def fake_yf(symbol, range_, interval):
        return [PricePoint(symbol=symbol, ts=NOW, close=1.0, source="yfinance")]

    monkeypatch.setattr(conn, "_get_json", boom)
    monkeypatch.setattr(conn, "_fetch_yfinance", fake_yf)
    rows = run(conn.fetch_yahoo(object(), "USO", "1y", "1d"))
    assert rows and rows[0].source == "yfinance"
    assert latest_per_symbol(rows)["USO"].close == 1.0
    assert PricesConnector.name == "prices" and PricesConnector.kind == "prices" and PricesConnector.requires_key is False
    assert prices.CONNECTOR_CLASS is PricesConnector


# ------------------------------------------------------------------------------------ weather

def test_parse_marine_and_forecast_pick_current_hour():
    m = parse_marine(marine_fixture(), now=NOW)
    assert len(m) == len(weather.SAMPLE_POINTS)
    first = m[0]
    assert first["lat"] == weather.SAMPLE_POINTS[0][1]
    assert first["wave_height_m"] == pytest.approx(0.5 + 0.01 * 12, abs=1e-6)  # hour 12 <= 12:30
    assert first["sample_ts"].startswith("2026-12-27T12:00")
    f = parse_forecast(forecast_fixture("km/h"), now=NOW)
    assert f[0]["wind_speed_ms"] == pytest.approx(5.0, rel=1e-6)  # km/h converted back to m/s
    f2 = parse_forecast(forecast_fixture("m/s"), now=NOW)
    assert f2[3]["wind_speed_ms"] == pytest.approx(8.0)
    # single-location dict payload also accepted
    one = parse_marine(marine_fixture()[0], now=NOW)
    assert len(one) == 1
    with pytest.raises(ValueError):
        parse_marine({"error": True, "reason": "bad coords"})


def test_merge_grid_and_get_conditions():
    grid = merge_grid(parse_marine(marine_fixture(), now=NOW), parse_forecast(forecast_fixture(), now=NOW), ts=NOW)
    assert len(grid["points"]) == len(weather.SAMPLE_POINTS)
    set_latest(grid)
    c = get_conditions(26.0, 51.0)  # near the Persian Gulf sample (26.5, 52.5)
    assert c["sample"] == "Persian Gulf" and c["available"] is True
    assert c["wave_height_m"] == pytest.approx(0.62, abs=1e-6) and c["wind_speed_ms"] == pytest.approx(5.0)
    assert c["distance_km"] < 300
    c2 = get_conditions(-20.0, -139.0)
    assert c2["sample"] == "Pacific S"
    set_latest({"ts": None, "points": []})
    assert get_conditions(0, 0)["available"] is False


def test_sea_state_factor_monotonic():
    assert sea_state_factor(None) == 1.0
    assert sea_state_factor(1.0) == 1.0
    assert 0.9 < sea_state_factor(2.0) < 1.0
    assert sea_state_factor(4.0) == pytest.approx(1 - 2.5 * 0.15)
    assert sea_state_factor(8.0) == 0.4
    assert sea_state_factor(1.0, wind_speed_ms=20) == pytest.approx(0.9)


def test_weather_poll_updates_memory_and_kv(db, monkeypatch):
    conn = WeatherConnector()
    urls: list[str] = []

    async def fake_get(client, url, *, params=None):
        urls.append(url)
        conn.requests.hit()
        assert params["latitude"].count(",") == len(weather.SAMPLE_POINTS) - 1
        if url == weather.MARINE_URL:
            assert "wave_height" in params["hourly"]
            return marine_fixture()
        if url == weather.FORECAST_URL:
            assert params["hourly"] == "wind_speed_10m" and params["wind_speed_unit"] == "ms"
            return forecast_fixture()
        raise AssertionError(url)

    monkeypatch.setattr(conn, "_get_json", fake_get)
    set_latest({"ts": None, "points": []})

    async def go():
        grid = await conn.poll(client=object(), db=db)
        raw = await db.get_kv(weather.KV_KEY)
        set_latest({"ts": None, "points": []})
        loaded = await weather.load_latest(db)
        return grid, raw, loaded

    grid, raw, loaded = run(go())
    assert urls == [weather.MARINE_URL, weather.FORECAST_URL]
    assert len(grid["points"]) == len(weather.SAMPLE_POINTS)
    snap = json.loads(raw)
    assert snap["points"][0]["name"] == "Persian Gulf" and snap["points"][0]["wave_height_m"] is not None
    assert loaded["points"] == snap["points"]
    assert conn.get_conditions(57.5, 3.0)["sample"] == "North Sea"
    assert conn.status.state == "live" and "req/day" in conn.status.detail and "max wave" in conn.status.detail
    assert conn.requests.total == 2
    assert WeatherConnector.name == "weather" and WeatherConnector.kind == "weather" and WeatherConnector.requires_key is False
    assert weather.CONNECTOR_CLASS is WeatherConnector
    assert len(weather.SAMPLE_POINTS) >= 15


def test_weather_poll_survives_one_endpoint_failing(db, monkeypatch):
    conn = WeatherConnector()

    async def fake_get(client, url, *, params=None):
        conn.requests.hit()
        if url == weather.MARINE_URL:
            raise RuntimeError("503")
        return forecast_fixture()

    monkeypatch.setattr(conn, "_get_json", fake_get)
    grid = run(conn.poll(client=object(), db=db))
    assert grid["points"][0]["wave_height_m"] is None and grid["points"][0]["wind_speed_ms"] == 5.0
    assert conn.last_errors == ["marine: RuntimeError"] and "errors:" in conn.status.detail
