"""Daily price bars are stamped at the END of their trading day (Donald's PR #20 finding 4a, builder C).

A bar labelled ``D`` holds D's close, which exists only once D is over; stamped ``D 00:00`` it was visible under the
clock cap 14+ hours early (a replay decision at 00:00 saw the close and filled at 14:30 the same day). Now every
``*:1d`` bar carries ``D 23:59:59 UTC``: Yahoo's chart bars (stamped at the session open, in the exchange's zone),
the yfinance fallback (indexed at local midnight) and the simulator's bars. Intraday bars keep their instants.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

os.environ.setdefault("TW_APP__DATA_DIR", tempfile.mkdtemp(prefix="tw-prices-"))

import pytest  # noqa: E402

from tankerwatch.ingest import prices  # noqa: E402
from tankerwatch.ingest.prices import PricesConnector, is_daily_source, parse_yahoo_chart  # noqa: E402
from tankerwatch.models import PricePoint, end_of_day  # noqa: E402

UTC = timezone.utc
NY = ZoneInfo("America/New_York")


def run(coro):
    return asyncio.run(coro)


def _chart(symbol: str, stamps: list[int], closes: list[float], gmtoffset: int | None = -18000) -> dict:
    meta = {"symbol": symbol, "currency": "USD"}
    if gmtoffset is not None:
        meta["gmtoffset"] = gmtoffset
        meta["exchangeTimezoneName"] = "America/New_York"
    return {"chart": {"result": [{"meta": meta, "timestamp": stamps,
                                  "indicators": {"quote": [{"open": closes, "high": closes, "low": closes,
                                                            "close": closes, "volume": [1] * len(closes)}]}}],
                      "error": None}}


# ------------------------------------------------------------------------------------ the helper
def test_end_of_day_is_2359_59_utc_of_the_bars_own_calendar_day():
    assert end_of_day(date(2026, 12, 15)) == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    assert end_of_day(datetime(2026, 12, 15, 14, 30, tzinfo=UTC)) == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    # a tz-aware instant keeps its OWN calendar date: midnight New York on the 15th is 05:00 UTC on the 15th
    assert end_of_day(datetime(2026, 12, 15, 0, 0, tzinfo=NY)) == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    # 20:00 New York on the 15th is already the 16th in UTC; the bar still belongs to the exchange's 15th
    assert end_of_day(datetime(2026, 12, 15, 20, 0, tzinfo=NY)) == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    assert end_of_day(datetime(2026, 12, 15, 1, 0)) == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)  # naive = UTC
    assert end_of_day(datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)).tzinfo is UTC


def test_is_daily_source_reads_the_bar_size_tag():
    assert all(is_daily_source(s) for s in ("yahoo:1d", "yfinance:1d", "simulator:1d", "sim:1d", "x:5d"))
    assert not any(is_daily_source(s) for s in ("yahoo:5m", "yahoo:1m", "simulator:tick", "yahoo", "eia", "", None, "a:d"))


# ------------------------------------------------------------------------------------ yahoo chart parsing
def test_yahoo_daily_bars_are_stamped_end_of_exchange_day():
    # Yahoo stamps US daily bars at the session open, 09:30 New York = 14:30 UTC
    d1 = int(datetime(2026, 12, 14, 14, 30, tzinfo=UTC).timestamp())
    d2 = int(datetime(2026, 12, 15, 14, 30, tzinfo=UTC).timestamp())
    rows = parse_yahoo_chart(_chart("USO", [d1, d2], [70.0, 71.0]), "USO", source="yahoo:1d")
    assert [p.ts for p in rows] == [datetime(2026, 12, 14, 23, 59, 59, tzinfo=UTC), datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)]
    assert [p.close for p in rows] == [70.0, 71.0] and all(p.source == "yahoo:1d" for p in rows)


def test_yahoo_daily_bar_uses_the_exchange_local_date_not_the_utc_date():
    # a futures session that Yahoo stamps at 18:00 New York on the 14th is 23:00 UTC on the 14th: still the 14th
    # locally; with an offset that pushes a UTC-late stamp across midnight, the local date decides.
    t = int(datetime(2026, 12, 14, 23, 0, tzinfo=UTC).timestamp())
    rows = parse_yahoo_chart(_chart("CL=F", [t], [72.0], gmtoffset=-18000), "CL=F", source="yahoo:1d")
    assert rows[0].ts == datetime(2026, 12, 14, 23, 59, 59, tzinfo=UTC)
    # an exchange east of UTC: 22:00 UTC on the 14th is already the 15th in Tokyo (+9 h)
    rows = parse_yahoo_chart(_chart("X", [int(datetime(2026, 12, 14, 22, 0, tzinfo=UTC).timestamp())], [1.0], gmtoffset=32400),
                             "X", source="yahoo:1d")
    assert rows[0].ts == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    # no gmtoffset in the payload: the UTC date is the label
    rows = parse_yahoo_chart(_chart("X", [t], [1.0], gmtoffset=None), "X", source="yahoo:1d")
    assert rows[0].ts == datetime(2026, 12, 14, 23, 59, 59, tzinfo=UTC)


def test_yahoo_intraday_and_untagged_bars_keep_their_exact_instants():
    t = int(datetime(2026, 12, 15, 14, 35, tzinfo=UTC).timestamp())
    for source in ("yahoo:5m", "yahoo"):
        rows = parse_yahoo_chart(_chart("USO", [t], [70.5]), "USO", source=source)
        assert rows[0].ts == datetime(2026, 12, 15, 14, 35, tzinfo=UTC) and rows[0].source == source


def test_fetch_yahoo_tags_daily_and_intraday_and_stamps_daily_at_end_of_day(monkeypatch):
    conn = PricesConnector()
    calls: list[dict] = []
    t = int(datetime(2026, 12, 15, 14, 30, tzinfo=UTC).timestamp())

    async def fake_get(client, url, *, params=None, headers=None, meter=None):
        calls.append(params)
        return _chart("USO", [t], [70.0])

    monkeypatch.setattr(conn, "_get_json", fake_get)
    daily = run(conn.fetch_yahoo(object(), "USO", "1y", "1d"))
    intra = run(conn.fetch_yahoo(object(), "USO", "1d", "5m"))
    assert daily[0].source == "yahoo:1d" and daily[0].ts == datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    assert intra[0].source == "yahoo:5m" and intra[0].ts == datetime(2026, 12, 15, 14, 30, tzinfo=UTC)
    assert [c["interval"] for c in calls] == ["1d", "5m"]


# ------------------------------------------------------------------------------------ yfinance fallback
def test_yfinance_daily_rows_are_stamped_end_of_their_local_day(monkeypatch):
    """The fallback indexes daily rows at midnight in the exchange's zone (05:00 UTC for New York); the bar belongs
    to that local day and is stamped at its end. 5-minute rows keep their instant in UTC."""
    pd = pytest.importorskip("pandas")

    class _Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, period, interval, auto_adjust):
            if interval == "1d":
                idx = pd.DatetimeIndex([pd.Timestamp("2026-12-14 00:00", tz="America/New_York"),
                                        pd.Timestamp("2026-12-15 00:00", tz="America/New_York")])
            else:
                idx = pd.DatetimeIndex([pd.Timestamp("2026-12-15 09:35", tz="America/New_York")])
            n = len(idx)
            return pd.DataFrame({"Open": [1.0] * n, "High": [1.0] * n, "Low": [1.0] * n, "Close": [70.0 + i for i in range(n)],
                                 "Volume": [10] * n}, index=idx)

    import sys, types
    fake = types.ModuleType("yfinance")
    fake.Ticker = _Ticker
    monkeypatch.setitem(sys.modules, "yfinance", fake)
    conn = PricesConnector()
    daily = run(conn._fetch_yfinance("USO", "1y", "1d"))
    assert [p.ts for p in daily] == [datetime(2026, 12, 14, 23, 59, 59, tzinfo=UTC), datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)]
    assert all(p.source == "yfinance:1d" for p in daily) and [p.close for p in daily] == [70.0, 71.0]
    intra = run(conn._fetch_yfinance("USO", "1d", "5m"))
    assert intra[0].ts == datetime(2026, 12, 15, 14, 35, tzinfo=UTC) and intra[0].source == "yfinance:5m"


def test_fetch_history_keeps_end_of_day_stamps_within_window(monkeypatch):
    conn = PricesConnector()
    now = datetime.now(UTC)
    stamps = [int((now - timedelta(days=d)).replace(hour=14, minute=30, second=0, microsecond=0).timestamp()) for d in (40, 3, 1)]

    async def fake_get(client, url, *, params=None, headers=None, meter=None):
        return _chart("BNO", stamps, [30.0, 31.0, 32.0])

    monkeypatch.setattr(conn, "_get_json", fake_get)
    rows = run(conn.fetch_history("BNO", days=30))
    assert len(rows) == 2 and all((p.ts.hour, p.ts.minute, p.ts.second) == (23, 59, 59) for p in rows)
    assert rows[-1].close == 32.0


# ------------------------------------------------------------------------------------ EIA / Alpha Vantage unchanged
def test_eia_and_alphavantage_daily_rows_are_not_1d_tagged_and_keep_midnight():
    """Reference series (never traded, read by the briefing against real time) keep their ``YYYY-MM-DD`` midnight
    stamps: they carry no ``:1d`` tag, so neither the ingest change nor the db migration touches them."""
    spot = prices.parse_eia({"response": {"data": [{"period": "2026-12-15", "series": "RWTC", "value": "70.1"}]}},
                            prices.EIA_SPOT_SERIES)
    assert spot[0].ts == datetime(2026, 12, 15, tzinfo=UTC) and spot[0].source == "eia" and not is_daily_source(spot[0].source)
    av = prices.parse_alphavantage({"data": [{"date": "2026-12-15", "value": "70.1"}]}, "WTI_SPOT")
    assert av[0].ts == datetime(2026, 12, 15, tzinfo=UTC) and not is_daily_source(av[0].source)


# ------------------------------------------------------------------------------------ poll: today's bar is in the future
def test_poll_publishes_the_newest_visible_row_not_todays_unfinished_daily_bar(monkeypatch):
    """Yahoo's live daily bar for today now carries today's 23:59:59 stamp, i.e. it lies in the future until the day
    is over. It is stored (history must be complete and the row is overwritten by every poll), but the quote that is
    published and shown as ``latest`` is the newest row visible under the clock cap: the 5-minute bar."""
    from tankerwatch.bus import bus
    from tankerwatch.db import Database
    import tempfile
    from pathlib import Path

    now = datetime.now(UTC).replace(microsecond=0)
    if now.hour == 23 and now.minute >= 58:
        pytest.skip("too close to midnight for a same-day fixture")
    today_open = now.replace(hour=14, minute=30, second=0)
    yesterday_open = today_open - timedelta(days=1)
    five_min = now - timedelta(minutes=3)

    conn = PricesConnector()
    monkeypatch.setattr(settings_module(), "get", _settings_get({"connectors.prices.symbols": ["USO"]}), raising=False)

    async def fake_get(client, url, *, params=None, headers=None, meter=None):
        if params["interval"] == "1d":
            return _chart("USO", [int(yesterday_open.timestamp()), int(today_open.timestamp())], [70.0, 71.0])
        return _chart("USO", [int(five_min.timestamp())], [70.6])

    monkeypatch.setattr(conn, "_get_json", fake_get)
    published: list[PricePoint] = []
    unsub = bus.subscribe("price", lambda t, d: published.append(d))
    tmp = Path(tempfile.mkdtemp(prefix="tw-prices-poll-"))

    async def go():
        db = await Database(tmp / "p.sqlite").connect()
        try:
            latest = await conn.poll(client=object(), db=db)
            cur = await db.conn.execute("SELECT ts, close, source FROM prices WHERE symbol='USO' ORDER BY ts")
            stored = [tuple(r) for r in await cur.fetchall()]
            visible = await db.latest_price("USO")
            return latest, stored, visible
        finally:
            await db.close()

    try:
        latest, stored, visible = run(go())
    finally:
        unsub()
    # all three rows are stored, today's daily bar at the end of today (in the future)
    assert [s[2] for s in stored] == ["yahoo:1d", "yahoo:5m", "yahoo:1d"]
    assert stored[-1][0] == end_of_day(now).isoformat() and stored[-1][1] == 71.0
    # the published / latest quote is the 5-minute bar, and so is the capped "latest price" read
    assert latest["USO"].source == "yahoo:5m" and latest["USO"].close == 70.6
    assert [p.source for p in published] == ["yahoo:5m"]
    assert visible is not None and visible.source == "yahoo:5m"
    assert conn.latest["USO"].source == "yahoo:5m"


def settings_module():
    from tankerwatch.config import settings
    return settings


def _settings_get(overrides: dict):
    from tankerwatch.config import settings
    original = settings.get

    def get(key, default=None):
        return overrides.get(key, original(key, default))
    return get


# ------------------------------------------------------------------- offline: red LED with a reason, quiet console
def test_offline_poll_fails_with_one_readable_reason(monkeypatch, caplog):
    """With Yahoo unreachable and yfinance returning nothing, the poll must raise (so the supervisor turns the LED
    red instead of leaving 'connecting - 0 symbols' for ever) with ONE summary line naming the cause, not two
    yfinance ERROR lines and a 'possibly delisted' claim per symbol."""
    import logging
    conn = PricesConnector()
    monkeypatch.setattr(settings_module(), "get", _settings_get({"connectors.prices.symbols": ["USO", "BNO", "XOM"]}), raising=False)

    async def fake_get(client, url, *, params=None, headers=None, meter=None):
        raise RuntimeError("HTTP 403 from https://query1.finance.yahoo.com/v8/finance/chart/USO")

    async def no_yf(symbol, range_, interval):
        return []

    monkeypatch.setattr(conn, "_get_json", fake_get)
    monkeypatch.setattr(conn, "_fetch_yfinance", no_yf)
    with caplog.at_level(logging.INFO, logger="tankerwatch.ingest.prices"):
        with pytest.raises(RuntimeError) as ei:
            run(conn.poll(client=object(), db=object()))
    msg = str(ei.value)
    assert msg.startswith("yahoo: 3 of 3 symbols failed (") and "HTTP 403" in msg and "RuntimeError" not in msg
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "3 of 3 symbols" in warnings[0].getMessage()
    assert logging.getLogger("yfinance").level >= logging.CRITICAL or not any("delisted" in r.getMessage() for r in caplog.records)


def test_connector_test_reports_the_yahoo_reason_when_both_routes_fail(monkeypatch):
    conn = PricesConnector()

    async def fake_get(client, url, *, params=None, headers=None, meter=None):
        raise RuntimeError("HTTP 403 from https://query1.finance.yahoo.com/v8/finance/chart/USO")

    async def no_yf(symbol, range_, interval):
        return []

    monkeypatch.setattr(conn, "_get_json", fake_get)
    monkeypatch.setattr(conn, "_fetch_yfinance", no_yf)
    ok, detail = run(conn.test())
    assert ok is False and "HTTP 403" in detail
