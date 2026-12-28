"""Alpaca broker (paper by default, live only behind the double lock) via the REST API.

Alpaca has no futures, so oil futures orders are routed to commission-free ETF proxies:
``CL=F -> USO`` and ``BZ=F -> BNO``.  Quantities are scaled by notional: one CL contract is worth
``price x 1000`` dollars, so the ETF share count is ``round(contracts x price x 1000 / etf_price)``.
``exposure('CL=F')`` converts the ETF holding back to contract-equivalents so the bot keeps working
in contracts.

Endpoints: ``GET /v2/account``, ``GET /v2/positions``, ``POST/GET/DELETE /v2/orders``; latest ETF
trade from ``data.alpaca.markets`` when no mark has been fed yet.

No network access happens at import time; ``httpx`` is only used inside the async methods.
Missing keys make ``connect()`` raise :class:`BrokerUnavailable` with a clear message and every
read method return an empty/zero result instead of crashing.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from ..bus import bus
from ..config import Settings, settings as default_settings
from ..db import Database
from ..models import Fill, Order, TradingPosition, utcnow
from .broker import (ETF_PROXY, PROXY_OF, BrokerError, BrokerUnavailable, OrderRejected, multiplier,
                     new_order_id)

log = logging.getLogger("tankerwatch.trading.alpaca")

PAPER_URL = "https://paper-api.alpaca.markets"
LIVE_URL = "https://api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"

_STATUS_MAP = {
    "new": "submitted", "accepted": "submitted", "pending_new": "submitted", "accepted_for_bidding": "submitted",
    "partially_filled": "partial", "filled": "filled", "canceled": "cancelled", "expired": "cancelled",
    "replaced": "cancelled", "pending_cancel": "submitted", "pending_replace": "submitted", "stopped": "cancelled",
    "rejected": "rejected", "suspended": "rejected", "done_for_day": "cancelled", "calculated": "submitted",
}


class AlpacaBroker:
    """Alpaca REST execution venue trading oil ETFs as proxies for oil futures."""

    name = "alpaca"

    def __init__(self, db: Optional[Database] = None, settings: Settings | None = None, timeout: float = 15.0) -> None:
        self.db = db
        self.settings = settings or default_settings
        self.timeout = timeout
        self._client: Any = None  # httpx.AsyncClient, created in connect()
        self._marks: dict[str, float] = {}
        self._connected = False
        self._proxy_orders: dict[str, Order] = {}  # our order id -> original (futures-denominated) order
        self.detail = "not connected"

    # ------------------------------------------------------------------ configuration
    def _keys(self) -> tuple[str, str]:
        return self.settings.key("alpaca_key"), self.settings.key("alpaca_secret")

    def key_present(self) -> bool:
        k, s = self._keys()
        return bool(k and s)

    def is_live(self) -> bool:
        """Live endpoint only when paper is switched off AND the double lock is satisfied."""
        if self.settings.get("trading.alpaca_paper", True):
            return False
        enabled = self.settings.get("trading.live_enabled", False)
        enabled = enabled if isinstance(enabled, bool) else str(enabled).strip().lower() in ("1", "true", "yes")
        return bool(enabled) and str(self.settings.get("trading.live_ack", "") or "").strip() == "I UNDERSTAND"

    @property
    def base_url(self) -> str:
        return LIVE_URL if self.is_live() else PAPER_URL

    def _headers(self) -> dict[str, str]:
        k, s = self._keys()
        return {"APCA-API-KEY-ID": k, "APCA-API-SECRET-KEY": s, "Accept": "application/json"}

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> None:
        if not self.key_present():
            self.detail = "missing API keys (keys.alpaca_key / keys.alpaca_secret)"
            raise BrokerUnavailable(f"alpaca: {self.detail}")
        try:
            import httpx
        except ImportError as e:  # pragma: no cover - httpx is a hard dependency
            raise BrokerUnavailable("alpaca: httpx not installed") from e
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self.base_url, headers=self._headers(), timeout=self.timeout)
        try:
            acct = await self._get("/v2/account")
        except BrokerError:
            raise
        except Exception as e:  # noqa: BLE001
            self.detail = f"unreachable: {type(e).__name__}: {e}"
            raise BrokerUnavailable(f"alpaca: {self.detail}") from e
        self._connected = True
        self.detail = f"{'LIVE' if self.is_live() else 'paper'} account {acct.get('account_number', '?')} ({acct.get('status', '?')})"
        log.info("alpaca connected: %s", self.detail)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
        self._connected = False

    async def test(self) -> tuple[bool, str]:
        """One-shot connectivity test for the Connectors screen."""
        try:
            await self.connect()
            return True, self.detail
        except BrokerUnavailable as e:
            return False, str(e)

    # ------------------------------------------------------------------ Broker API
    async def submit(self, order: Order) -> Order:
        if not self._connected:
            raise BrokerUnavailable(f"alpaca: not connected ({self.detail})")
        if order.qty <= 0:
            raise OrderRejected("quantity must be positive")
        if not order.id:
            order.id = new_order_id()
        order.broker = self.name
        venue_symbol, venue_qty, venue_limit = await self._to_venue(order)
        if venue_qty <= 0:
            order.status = "rejected"
            order.note = f"proxy quantity rounds to zero ({order.qty:g} {order.symbol} -> {venue_symbol})"
            await self._persist(order)
            raise OrderRejected(order.note)
        # A reducing/flattening order can never sell more shares than are held: with ETF proxies the
        # share count drifts against the futures mark, and rounding would otherwise leave a 1-share
        # stub position (or flip it) every time the bot "flattens".
        held = await self._venue_shares(venue_symbol)
        if held and (held > 0) != (order.side == "buy") and abs(held) < venue_qty:
            if abs(order.qty - abs(await self.exposure(order.symbol))) < 0.5 or "flatten" in (order.note or ""):
                venue_qty = int(abs(held))
        payload: dict[str, Any] = {"symbol": venue_symbol, "qty": str(venue_qty), "side": order.side,
                                   "type": order.type, "time_in_force": "day", "client_order_id": order.id}
        if order.type == "limit":
            payload["limit_price"] = f"{venue_limit:.2f}"
        try:
            resp = await self._post("/v2/orders", payload)
        except BrokerError as e:
            order.status = "rejected"
            order.note = str(e)
            await self._persist(order)
            raise
        order.status = _STATUS_MAP.get(str(resp.get("status", "")), "submitted")  # type: ignore[assignment]
        order.note = f"alpaca {resp.get('id', '')}: {venue_qty} {venue_symbol}"
        self._proxy_orders[order.id] = order
        await self._persist(order)
        log.info("alpaca order %s -> %s %s %s (%s)", order.id, order.side, venue_qty, venue_symbol, order.status)
        return order

    async def cancel(self, order_id: str) -> None:
        if not self._connected:
            return
        try:
            await self._request("DELETE", f"/v2/orders:by_client_order_id?client_order_id={order_id}")
        except BrokerError as e:
            log.warning("alpaca cancel %s failed: %s", order_id, e)
            return
        order = self._proxy_orders.get(order_id)
        if order is not None:
            order.status = "cancelled"
            await self._persist(order)

    async def positions(self) -> list[TradingPosition]:
        """Open ETF positions as held at Alpaca (symbols are the venue symbols, e.g. USO)."""
        if not self._connected:
            return []
        rows = await self._get("/v2/positions")
        out: list[TradingPosition] = []
        for r in rows or []:
            sym = str(r.get("symbol", ""))
            qty = float(r.get("qty", 0) or 0)
            if str(r.get("side", "long")) == "short" and qty > 0:
                qty = -qty
            mkt = float(r.get("current_price") or r.get("avg_entry_price") or 0)
            self._marks.setdefault(sym, mkt)
            out.append(TradingPosition(symbol=sym, qty=qty, avg_price=float(r.get("avg_entry_price") or 0),
                                       market_price=mkt, unrealized_pnl=float(r.get("unrealized_pl") or 0),
                                       realized_pnl=0.0))
        return out

    async def cash(self) -> float:
        if not self._connected:
            return 0.0
        acct = await self._get("/v2/account")
        return float(acct.get("cash", 0) or 0)

    async def equity(self) -> float:
        if not self._connected:
            return 0.0
        acct = await self._get("/v2/account")
        return float(acct.get("equity", acct.get("portfolio_value", 0)) or 0)

    async def _venue_shares(self, venue: str) -> float:
        for p in await self.positions():
            if p.symbol == venue:
                return float(p.qty)
        return 0.0

    async def exposure(self, symbol: str) -> float:
        """Holding in ``symbol``'s own units: *whole* contract-equivalents for futures proxied by ETFs.

        The ETF/futures price ratio drifts intraday, so the raw share-derived figure for a 3-contract
        proxy reads 2.97 one minute and 3.02 the next; reported fractionally it makes the bot rebalance
        by a handful of shares on every signal.  Rounding to whole contracts (the only unit the bot can
        target) stops that churn; a residual under half a contract is treated as flat.
        """
        if not self._connected:
            return 0.0
        venue = ETF_PROXY.get(symbol, symbol)
        shares = await self._venue_shares(venue)
        if symbol == venue or shares == 0:
            return shares
        fut_price = self._marks.get(symbol)
        etf_price = self._marks.get(venue)
        if not fut_price or not etf_price:
            return 0.0
        return float(round(shares * etf_price / (fut_price * multiplier(symbol))))

    async def order_status(self, order_id: str) -> Optional[Order]:
        """Refresh a working order from Alpaca (by our client_order_id); records a Fill once filled."""
        order = self._proxy_orders.get(order_id)
        if order is None or not self._connected:
            return order
        try:
            resp = await self._get(f"/v2/orders:by_client_order_id?client_order_id={order_id}")
        except BrokerError as e:
            log.debug("alpaca order status %s: %s", order_id, e)
            return order
        new_status = _STATUS_MAP.get(str(resp.get("status", "")), order.status)
        if new_status != order.status:
            order.status = new_status  # type: ignore[assignment]
            await self._persist(order)
            if new_status == "filled" and self.db is not None:
                try:
                    filled_qty = float(resp.get("filled_qty") or 0)
                    px = float(resp.get("filled_avg_price") or 0)
                    await self.db.add_fill(Fill(order_id=order.id, ts=utcnow(), symbol=order.symbol, side=order.side,
                                                qty=order.qty, price=px, commission=0.0))
                    log.info("alpaca fill %s: %g %s @ %.2f", order.id, filled_qty, ETF_PROXY.get(order.symbol, order.symbol), px)
                except Exception as e:  # noqa: BLE001
                    log.debug("alpaca fill record failed: %s", e)
        if new_status in ("filled", "cancelled", "rejected"):
            self._proxy_orders.pop(order_id, None)
        return order

    async def mark(self, symbol: str, price: float) -> None:
        if price and price > 0:
            self._marks[symbol] = float(price)

    # ------------------------------------------------------------------ proxy maths
    async def _to_venue(self, order: Order) -> tuple[str, int, Optional[float]]:
        """Translate a futures-denominated order into (etf_symbol, shares, etf_limit)."""
        venue = ETF_PROXY.get(order.symbol)
        if venue is None:
            return order.symbol, int(round(order.qty)), order.limit_price
        fut_price = order.limit_price or self._marks.get(order.symbol)
        if not fut_price:
            raise OrderRejected(f"no price for {order.symbol}; feed a mark before submitting")
        etf_price = await self._etf_price(venue)
        if not etf_price:
            raise OrderRejected(f"no price for proxy ETF {venue}")
        contract_notional = fut_price * multiplier(order.symbol)
        shares = int(round(order.qty * contract_notional / etf_price))
        limit = None
        if order.type == "limit" and order.limit_price is not None:
            # Keep the same relative distance from the current mark on the ETF.
            mark = self._marks.get(order.symbol) or fut_price
            limit = round(etf_price * (order.limit_price / mark), 2)
        return venue, shares, limit

    async def _etf_price(self, venue: str) -> Optional[float]:
        if venue in self._marks:
            return self._marks[venue]
        try:
            data = await self._request("GET", f"{DATA_URL}/v2/stocks/{venue}/trades/latest")
            price = float((data or {}).get("trade", {}).get("p", 0) or 0)
        except Exception as e:  # noqa: BLE001
            log.warning("alpaca latest trade for %s unavailable: %s", venue, e)
            return None
        if price > 0:
            self._marks[venue] = price
            return price
        return None

    # ------------------------------------------------------------------ transport
    async def _get(self, path: str) -> Any:
        return await self._request("GET", path)

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        return await self._request("POST", path, payload)

    async def _request(self, method: str, path: str, payload: Optional[dict[str, Any]] = None) -> Any:
        if self._client is None:
            raise BrokerUnavailable("alpaca: not connected")
        try:
            resp = await self._client.request(method, path, json=payload)
        except Exception as e:  # noqa: BLE001
            raise BrokerUnavailable(f"alpaca: transport error {type(e).__name__}: {e}") from e
        if resp.status_code == 401 or resp.status_code == 403:
            raise BrokerUnavailable("alpaca: authentication failed (check keys.alpaca_key / alpaca_secret)")
        if resp.status_code >= 400:
            try:
                msg = resp.json().get("message", resp.text)
            except Exception:  # noqa: BLE001
                msg = resp.text
            if resp.status_code == 422 or resp.status_code == 403:
                raise OrderRejected(f"alpaca rejected: {msg}")
            raise BrokerError(f"alpaca HTTP {resp.status_code}: {msg}")
        if resp.status_code == 204 or not resp.content:
            return {}
        return resp.json()

    async def _persist(self, order: Order) -> None:
        if self.db is not None:
            await self.db.upsert_order(order)
        await bus.publish("order", order)


__all__ = ["AlpacaBroker", "PAPER_URL", "LIVE_URL", "DATA_URL", "ETF_PROXY", "PROXY_OF"]
