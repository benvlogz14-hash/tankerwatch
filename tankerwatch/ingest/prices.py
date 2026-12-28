"""Oil price feed: Yahoo Finance chart API (free, no key), EIA v2 (free key), Alpha Vantage (free key).

Every ``poll_seconds`` the connector:

1. Pulls daily history (``range=1y&interval=1d``) and the latest intraday bars
   (``range=1d&interval=5m``) for each configured symbol (``CL=F``, ``BZ=F``, ``USO``, ``BNO``)
   from Yahoo's chart endpoint with a browser-like User-Agent; falls back to the ``yfinance``
   package when the direct call fails.
2. If ``keys.eia`` is set: WTI (RWTC -> ``WTI_SPOT``) and Brent (RBRTE -> ``BRENT_SPOT``) daily
   spot prices plus weekly US commercial crude stocks (WCRSTUS1 -> ``US_CRUDE_STOCKS_KBBL``).
3. If ``keys.alphavantage`` is set: the WTI / BRENT daily series, capped well inside the free
   tier's 25 requests/day.

Rows are stored with ``db.add_prices`` and the newest :class:`PricePoint` per symbol is
published on the ``'price'`` topic. **Daily bars (``*:1d``) are stamped 23:59:59 UTC of their trading
day** (:func:`tankerwatch.models.end_of_day`; Donald's finding 4a), so under the clock cap a day's close
is visible only once the day is over; intraday bars keep their exact timestamps. :meth:`PricesConnector.fetch_history` is the backfill
entry point used by analytics.

No network access happens at import time; ``yfinance`` is imported lazily.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from ..bus import bus
from ..config import settings
from ..db import get_db
from ..models import read_cap
from ..models import PricePoint, end_of_day, utcnow
from .base import Connector, why
from .flights import RequestMeter

log = logging.getLogger("tankerwatch.ingest.prices")

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
EIA_SPOT_URL = "https://api.eia.gov/v2/petroleum/pri/spt/data/"
EIA_STOCKS_URL = "https://api.eia.gov/v2/petroleum/stoc/wstk/data/"
ALPHAVANTAGE_URL = "https://www.alphavantage.co/query"

BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}
HTTP_TIMEOUT_S = 25.0

DEFAULT_SYMBOLS = ["CL=F", "BZ=F", "USO", "BNO"]

# EIA series -> TankerWatch symbol
EIA_SPOT_SERIES = {"RWTC": "WTI_SPOT", "RBRTE": "BRENT_SPOT"}
EIA_STOCK_SERIES = {"WCRSTUS1": "US_CRUDE_STOCKS_KBBL"}
EIA_SPOT_REFRESH_S = 6 * 3600       # daily data; no point hammering it
EIA_STOCKS_REFRESH_S = 12 * 3600    # weekly data

# Alpha Vantage: function -> symbol. Free tier 25 req/day; we use at most 2/day.
ALPHAVANTAGE_FUNCTIONS = {"WTI": "WTI_SPOT", "BRENT": "BRENT_SPOT"}
ALPHAVANTAGE_DAILY_CAP = 25
ALPHAVANTAGE_SELF_CAP = 4           # our own ceiling, leaving headroom for other users of the key
ALPHAVANTAGE_REFRESH_S = 24 * 3600


# ----------------------------------------------------------------------------- parsing

def _f(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, str):
        v = v.strip()
        if v in ("", ".", "NA", "N/A", "null"):
            return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None  # NaN check


def _parse_day(s: str) -> Optional[datetime]:
    """Parse ``YYYY-MM-DD`` (or ISO datetime) into a UTC midnight datetime."""
    if not s:
        return None
    s = str(s).strip()
    try:
        if len(s) == 10:
            d = date.fromisoformat(s)
            return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        if len(s) == 7:  # monthly 'YYYY-MM'
            d = date.fromisoformat(s + "-01")
            return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def is_daily_source(source: Optional[str]) -> bool:
    """True when the bar-size tag at the end of ``source`` is a whole number of days (``yahoo:1d``, ``yfinance:1d``)."""
    tag = str(source or "").rsplit(":", 1)[-1].lower()
    return len(tag) >= 2 and tag.endswith("d") and tag[:-1].isdigit()


def parse_yahoo_chart(payload: dict[str, Any], symbol: Optional[str] = None,
                      source: str = "yahoo") -> list[PricePoint]:
    """Parse a Yahoo ``/v8/finance/chart`` response into PricePoints (oldest first).

    Reads ``chart.result[0].timestamp`` and ``indicators.quote[0]`` (open/high/low/close/volume).
    Bars whose close is null (Yahoo pads holidays and the live partial bar) are skipped.

    **Daily bars are stamped at the end of their trading day** (finding 4a): when ``source`` carries a day-sized
    tag (``yahoo:1d``), each bar's ``ts`` becomes 23:59:59 UTC of the exchange-local calendar day Yahoo stamped
    it on (``meta.gmtoffset`` gives the exchange offset; Yahoo stamps daily bars at the session open, e.g. 14:30
    UTC for US funds). Intraday bars keep their exact timestamps. A bar labelled ``D`` holds D's close, so under
    the read cap it is visible only once D is over, never during the day it describes.
    """
    chart = (payload or {}).get("chart") or {}
    if chart.get("error"):
        raise ValueError(f"yahoo chart error: {chart['error']}")
    results = chart.get("result") or []
    if not results:
        return []
    res = results[0] or {}
    meta = res.get("meta") or {}
    sym = symbol or str(meta.get("symbol") or "")
    stamps = res.get("timestamp") or []
    quotes = ((res.get("indicators") or {}).get("quote") or [{}])[0] or {}
    opens, highs, lows = quotes.get("open") or [], quotes.get("high") or [], quotes.get("low") or []
    closes, vols = quotes.get("close") or [], quotes.get("volume") or []

    def at(arr: list, i: int) -> Optional[float]:
        return _f(arr[i]) if i < len(arr) else None

    daily = is_daily_source(source)
    gmtoffset = _f(meta.get("gmtoffset")) or 0.0
    out: list[PricePoint] = []
    for i, t in enumerate(stamps):
        close = at(closes, i)
        tf = _f(t)
        if close is None or tf is None:
            continue
        ts = datetime.fromtimestamp(tf, tz=timezone.utc)
        if daily:
            # the exchange-local calendar day of the bar, stamped at its end
            ts = end_of_day((ts + timedelta(seconds=gmtoffset)).date())
        out.append(PricePoint(symbol=sym, ts=ts,
                              open=at(opens, i), high=at(highs, i), low=at(lows, i), close=close,
                              volume=at(vols, i), source=source))
    out.sort(key=lambda p: p.ts)
    return out


def parse_eia(payload: dict[str, Any], series_map: Optional[dict[str, str]] = None,
              symbol: Optional[str] = None, source: str = "eia") -> list[PricePoint]:
    """Parse an EIA v2 ``/data/`` response into PricePoints.

    Each row in ``response.data`` carries ``period`` (``YYYY-MM-DD``), ``series`` and ``value``.
    ``series_map`` maps EIA series ids to TankerWatch symbols; when the row has no ``series``
    field, ``symbol`` is used. Weekly stock values are in thousand barrels and stored as-is in
    ``close``.
    """
    series_map = series_map or {**EIA_SPOT_SERIES, **EIA_STOCK_SERIES}
    body = (payload or {}).get("response") or {}
    if (payload or {}).get("error"):
        raise ValueError(f"eia error: {payload['error']}")
    out: list[PricePoint] = []
    for row in body.get("data") or []:
        if not isinstance(row, dict):
            continue
        val = _f(row.get("value"))
        ts = _parse_day(row.get("period"))
        sid = row.get("series")
        sym = series_map.get(str(sid), None) if sid else symbol
        if sym is None:
            sym = symbol
        if val is None or ts is None or not sym:
            continue
        out.append(PricePoint(symbol=sym, ts=ts, close=val, source=source))
    out.sort(key=lambda p: (p.symbol, p.ts))
    return out


def parse_alphavantage(payload: dict[str, Any], symbol: str, source: str = "alphavantage") -> list[PricePoint]:
    """Parse an Alpha Vantage commodity response ``{"data":[{"date","value"}]}``.

    Alpha Vantage returns ``"."`` for missing values and an ``Information``/``Note`` key when the
    daily quota is exceeded; the latter raises so the caller can back off.
    """
    if not payload:
        return []
    for k in ("Information", "Note", "Error Message"):
        if payload.get(k):
            raise RuntimeError(f"alphavantage: {payload[k]}")
    out: list[PricePoint] = []
    for row in payload.get("data") or []:
        if not isinstance(row, dict):
            continue
        val = _f(row.get("value"))
        ts = _parse_day(row.get("date"))
        if val is None or ts is None:
            continue
        out.append(PricePoint(symbol=symbol, ts=ts, close=val, source=source))
    out.sort(key=lambda p: p.ts)
    return out


def latest_per_symbol(rows: list[PricePoint]) -> dict[str, PricePoint]:
    """Pick the newest PricePoint for each symbol."""
    best: dict[str, PricePoint] = {}
    for p in rows:
        cur = best.get(p.symbol)
        if cur is None or p.ts > cur.ts:
            best[p.symbol] = p
    return best


def yahoo_range_for_days(days: int) -> str:
    """Map a day count onto Yahoo's accepted ``range`` tokens."""
    if days <= 5:
        return "5d"
    if days <= 31:
        return "1mo"
    if days <= 93:
        return "3mo"
    if days <= 186:
        return "6mo"
    if days <= 366:
        return "1y"
    if days <= 731:
        return "2y"
    if days <= 1830:
        return "5y"
    return "10y"


# ----------------------------------------------------------------------------- connector

def _replay_active() -> bool:
    """True while a replay session owns the clock (``tankerwatch.replay.current_id()``); never raises."""
    try:
        from .. import replay
        return replay.current_id() is not None
    except Exception:  # noqa: BLE001
        return False


class PricesConnector(Connector):
    """Polls oil benchmarks from Yahoo (always) plus EIA / Alpha Vantage when keys exist."""

    name = "prices"
    kind = "prices"
    requires_key = False
    key_names = ("eia", "alphavantage")
    monthly_cost_usd = 0.0

    def __init__(self) -> None:
        super().__init__()
        self.requests = RequestMeter(daily_budget=None)
        self.yahoo_meter = RequestMeter(daily_budget=None)
        self.eia_meter = RequestMeter(daily_budget=None)
        self.alphavantage_meter = RequestMeter(daily_budget=ALPHAVANTAGE_DAILY_CAP)
        self._last_eia_spot_at: float = 0.0
        self._last_eia_stocks_at: float = 0.0
        self._last_av_at: dict[str, float] = {}
        self._yahoo_history_done: set[str] = set()
        self.latest: dict[str, PricePoint] = {}
        self.last_poll_at: Optional[datetime] = None
        self.last_errors: list[str] = []

    # --- config ---
    @property
    def symbols(self) -> list[str]:
        syms = settings.get("connectors.prices.symbols", DEFAULT_SYMBOLS) or DEFAULT_SYMBOLS
        if isinstance(syms, str):
            syms = [s.strip() for s in syms.split(",") if s.strip()]
        return [str(s) for s in syms]

    @property
    def poll_seconds(self) -> float:
        try:
            return max(30.0, float(settings.get("connectors.prices.poll_seconds", 300)))
        except (TypeError, ValueError):
            return 300.0

    def key_present(self) -> bool:  # Yahoo needs no key; EIA/AV are optional extras
        return True

    # --- HTTP ---
    async def _get_json(self, client: httpx.AsyncClient, url: str, *, params: Optional[dict[str, Any]] = None,
                        headers: Optional[dict[str, str]] = None, meter: Optional[RequestMeter] = None) -> Any:
        """GET + JSON decode with request accounting. Tests monkeypatch this method."""
        self.requests.hit()
        if meter is not None:
            meter.hit()
        r = await client.get(url, params=params, headers=headers or BROWSER_HEADERS, timeout=HTTP_TIMEOUT_S)
        if r.status_code >= 400:
            # Never let the request URL (which carries ?api_key=… for EIA / Alpha Vantage) into an exception
            # message: those end up in status.detail, the log ring and the WebSocket stream.
            raise RuntimeError(f"HTTP {r.status_code} from {r.url.copy_with(query=None)}")
        return r.json()

    # --- Yahoo ---
    async def fetch_yahoo(self, client: httpx.AsyncClient, symbol: str, range_: str = "1y",
                          interval: str = "1d") -> list[PricePoint]:
        """Direct Yahoo chart call; falls back to yfinance on any failure."""
        try:
            payload = await self._get_json(client, YAHOO_CHART_URL.format(symbol=symbol),
                                           params={"range": range_, "interval": interval,
                                                   "includePrePost": "false", "events": "div,splits"},
                                           meter=self.yahoo_meter)
            return parse_yahoo_chart(payload, symbol, source=f"yahoo:{interval}")
        except Exception as e:  # noqa: BLE001
            log.debug("yahoo direct fetch failed for %s (%s); trying yfinance", symbol, e)
            rows = await self._fetch_yfinance(symbol, range_, interval)
            if rows:
                return rows
            # Neither route produced a bar: say why (the direct error), so the poll can count it and the LED
            # goes red with a reason instead of sitting on "connecting - 0 symbols" for ever.
            raise RuntimeError(f"yahoo: {why(e, 100)}") from e

    async def _fetch_yfinance(self, symbol: str, range_: str, interval: str) -> list[PricePoint]:
        """Fallback via the yfinance package (run in a worker thread). Returns [] if unavailable."""
        try:
            import yfinance as yf  # noqa: WPS433 - optional, lazy
        except Exception:  # noqa: BLE001
            return []
        # yfinance shouts two red ERROR lines per symbol when offline ("possibly delisted"); that is misleading on a
        # console with no internet, so it stays quiet and the poll reports one summary warning instead.
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)

        source = f"yfinance:{interval}"
        daily = is_daily_source(source)

        def _pull() -> list[PricePoint]:
            df = yf.Ticker(symbol).history(period=range_, interval=interval, auto_adjust=False)
            rows: list[PricePoint] = []
            if df is None or df.empty:
                return rows
            for idx, r in df.iterrows():
                close = _f(r.get("Close"))
                if close is None:
                    continue
                ts = idx.to_pydatetime()
                ts = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
                # daily rows: yfinance indexes them at midnight in the exchange's zone; the bar belongs to that
                # local calendar day and is stamped at its end (finding 4a). Intraday rows keep their instant.
                ts = end_of_day(ts) if daily else ts.astimezone(timezone.utc)
                rows.append(PricePoint(symbol=symbol, ts=ts, open=_f(r.get("Open")),
                                       high=_f(r.get("High")), low=_f(r.get("Low")), close=close,
                                       volume=_f(r.get("Volume")), source=source))
            rows.sort(key=lambda p: p.ts)
            return rows

        self.requests.hit()
        self.yahoo_meter.hit()
        try:
            return await asyncio.to_thread(_pull)
        except Exception as e:  # noqa: BLE001
            log.debug("yfinance fallback failed for %s: %s", symbol, e)   # the poll logs one summary line
            return []

    async def fetch_history(self, symbol: str, days: int = 365) -> list[PricePoint]:
        """Backfill ``days`` of daily bars for ``symbol`` (Yahoo, then yfinance). Does not persist."""
        since = utcnow() - timedelta(days=days)
        async with httpx.AsyncClient(headers=BROWSER_HEADERS) as client:
            rows = await self.fetch_yahoo(client, symbol, yahoo_range_for_days(days), "1d")
        return [p for p in rows if p.ts >= since]

    # --- EIA ---
    def eia_key(self) -> str:
        return settings.key("eia")

    async def fetch_eia(self, client: httpx.AsyncClient, force: bool = False) -> list[PricePoint]:
        """Daily WTI/Brent spot + weekly crude stocks (only when ``keys.eia`` is configured)."""
        key = self.eia_key()
        if not key:
            return []
        rows: list[PricePoint] = []
        now = time.time()
        if force or now - self._last_eia_spot_at >= EIA_SPOT_REFRESH_S:
            params: dict[str, Any] = {"api_key": key, "frequency": "daily", "data[0]": "value",
                                      "sort[0][column]": "period", "sort[0][direction]": "desc", "length": 800}
            # facets[series][] repeated -> pass as list of tuples
            q = list(params.items()) + [("facets[series][]", s) for s in EIA_SPOT_SERIES]
            payload = await self._get_json(client, EIA_SPOT_URL, params=q, meter=self.eia_meter)
            rows.extend(parse_eia(payload, EIA_SPOT_SERIES))
            self._last_eia_spot_at = now
        if force or now - self._last_eia_stocks_at >= EIA_STOCKS_REFRESH_S:
            params = {"api_key": key, "frequency": "weekly", "data[0]": "value",
                      "sort[0][column]": "period", "sort[0][direction]": "desc", "length": 300}
            q = list(params.items()) + [("facets[series][]", s) for s in EIA_STOCK_SERIES]
            payload = await self._get_json(client, EIA_STOCKS_URL, params=q, meter=self.eia_meter)
            rows.extend(parse_eia(payload, EIA_STOCK_SERIES))
            self._last_eia_stocks_at = now
        return rows

    # --- Alpha Vantage ---
    def alphavantage_key(self) -> str:
        return settings.key("alphavantage")

    async def fetch_alphavantage(self, client: httpx.AsyncClient, force: bool = False) -> list[PricePoint]:
        """WTI + BRENT daily series, at most once per function per day and never past the cap."""
        key = self.alphavantage_key()
        if not key:
            return []
        rows: list[PricePoint] = []
        now = time.time()
        for fn, sym in ALPHAVANTAGE_FUNCTIONS.items():
            if not force and now - self._last_av_at.get(fn, 0.0) < ALPHAVANTAGE_REFRESH_S:
                continue
            if self.alphavantage_meter.per_day() >= ALPHAVANTAGE_SELF_CAP or self.alphavantage_meter.exhausted():
                log.info("alphavantage daily cap reached; skipping %s", fn)
                break
            payload = await self._get_json(client, ALPHAVANTAGE_URL,
                                           params={"function": fn, "interval": "daily", "apikey": key},
                                           meter=self.alphavantage_meter)
            self._last_av_at[fn] = now
            rows.extend(parse_alphavantage(payload, sym))
        return rows

    # --- one poll ---
    async def poll(self, client: Optional[httpx.AsyncClient] = None, db=None) -> dict[str, PricePoint]:
        """Fetch every source, persist, publish the latest point per symbol. Returns that dict."""
        own = client is None
        client = client or httpx.AsyncClient(headers=BROWSER_HEADERS)
        errors: list[str] = []
        rows: list[PricePoint] = []
        yahoo_failed: dict[str, str] = {}
        try:
            for sym in self.symbols:
                try:
                    if sym not in self._yahoo_history_done:
                        hist = await self.fetch_yahoo(client, sym, "1y", "1d")
                        if hist:
                            self._yahoo_history_done.add(sym)
                        rows.extend(hist)
                    rows.extend(await self.fetch_yahoo(client, sym, "1d", "5m"))
                except Exception as e:  # noqa: BLE001
                    yahoo_failed[sym] = why(e, 100)
                    log.debug("yahoo %s failed: %s", sym, e)
            if yahoo_failed:
                # one line per poll, not two per symbol
                first = next(iter(yahoo_failed.values()))
                errors.append(f"yahoo: {len(yahoo_failed)} of {len(self.symbols)} symbols failed ({first})")
                log.warning("prices: yahoo failed for %d of %d symbols (%s): %s", len(yahoo_failed), len(self.symbols),
                            ", ".join(list(yahoo_failed)[:6]) + ("…" if len(yahoo_failed) > 6 else ""), first)
            try:
                rows.extend(await self.fetch_eia(client))
            except Exception as e:  # noqa: BLE001
                errors.append(f"eia: {type(e).__name__}")
                log.warning("eia failed: %s", e)
            try:
                rows.extend(await self.fetch_alphavantage(client))
            except Exception as e:  # noqa: BLE001
                errors.append(f"alphavantage: {type(e).__name__}")
                log.warning("alphavantage failed: %s", e)

            if not rows and errors:
                raise RuntimeError("; ".join(errors))
            db = db or await get_db()
            if rows:
                await db.add_prices(rows)
            # Clock-capped publishing: a bar newer than the simulated/replay clock is stored (history must be
            # complete) but never pushed to the bot, the briefing or the Markets screen. Daily bars are stamped at
            # the END of their day, so today's still-running Yahoo bar sits in the future until the day is over:
            # the "latest" quote is the newest row that is visible now (normally the newest 5-minute bar).
            cap = read_cap()
            latest = latest_per_symbol([p for p in rows if p.ts <= cap])
            for sym, p in latest.items():
                prev = self.latest.get(sym)
                if prev is None or p.ts >= prev.ts:
                    self.latest[sym] = p
            if rows:
                self.mark_live(len(rows))
            # While a replay owns the clock nothing is published at all - the replay driver re-publishes the
            # stored bars itself.
            if _replay_active():
                log.debug("prices: replay active, %d rows stored and not published", len(rows))
            else:
                for p in latest.values():
                    await bus.publish("price", p)
            self.last_poll_at = utcnow()
            self.last_errors = errors
            self.status.detail = self._detail(errors)
            await bus.publish("status", self.status)
            return latest
        finally:
            if own:
                await client.aclose()

    def _detail(self, errors: Optional[list[str]] = None) -> str:
        parts = [f"{len(self.latest)} symbols", f"{self.requests.per_day()} req/day",
                 f"yahoo {self.yahoo_meter.per_day()}"]
        if self.eia_key():
            parts.append(f"eia {self.eia_meter.per_day()}")
        if self.alphavantage_key():
            parts.append(f"alphavantage {self.alphavantage_meter.summary()}")
        quotes = [f"{s}={p.close:.2f}" for s, p in sorted(self.latest.items()) if s in ("CL=F", "BZ=F")]
        if quotes:
            parts.append(" ".join(quotes))
        if errors:
            parts.append("errors: " + ", ".join(errors))
        return " · ".join(parts)

    # --- lifecycle ---
    async def run(self) -> None:
        async with httpx.AsyncClient(headers=BROWSER_HEADERS) as client:
            while not self._stop.is_set():
                await self.poll(client)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
                except asyncio.TimeoutError:
                    pass

    async def test(self) -> tuple[bool, str]:
        """Fetch one symbol's latest bars; report the last close."""
        sym = (self.symbols or DEFAULT_SYMBOLS)[0]
        try:
            async with httpx.AsyncClient(headers=BROWSER_HEADERS) as client:
                rows = await self.fetch_yahoo(client, sym, "5d", "1d")
            if not rows:
                return False, f"no data returned for {sym}"
            last = rows[-1]
            extras = []
            if self.eia_key():
                extras.append("EIA key set")
            if self.alphavantage_key():
                extras.append("Alpha Vantage key set")
            tail = f" ({', '.join(extras)})" if extras else ""
            return True, f"{sym} {last.close:.2f} @ {last.ts:%Y-%m-%d} via {last.source}{tail}"
        except Exception as e:  # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"


CONNECTOR_CLASS = PricesConnector
