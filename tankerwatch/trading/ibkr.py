"""Interactive Brokers broker for CL/BZ futures (and oil ETFs) through ``ib_insync``.

``ib_insync`` is optional and is **only imported inside** :meth:`IBKRBroker.connect`, so this
module always imports cleanly.  Without the library ``connect()`` raises :class:`NotInstalled`
with install instructions.  The TWS / IB Gateway connection parameters come from
``trading.ibkr.{host,port,client_id}`` (default 127.0.0.1:7497 = paper TWS).

Live ports (7496 TWS live, 4001 Gateway live) are refused unless ``trading.live_enabled`` is true
and ``trading.live_ack`` equals ``I UNDERSTAND``.

Contract resolution: ``CL=F -> Future('CL', 'NYMEX')`` and ``BZ=F -> Future('BZ', 'NYMEX')``, picking
the front month (nearest expiry at least a few days out) from ``reqContractDetailsAsync``;
``USO``/``BNO`` -> ``Stock(sym, 'SMART', 'USD')``.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from ..bus import bus
from ..config import Settings, settings as default_settings
from ..db import Database
from ..models import Order, TradingPosition, utcnow
from .broker import LIVE_ACK_PHRASE, BrokerError, BrokerUnavailable, NotInstalled, OrderRejected, new_order_id

log = logging.getLogger("tankerwatch.trading.ibkr")

FUTURE_SPECS: dict[str, tuple[str, str]] = {"CL=F": ("CL", "NYMEX"), "BZ=F": ("BZ", "NYMEX")}
LIVE_PORTS = {7496, 4001}
#: Avoid rolling into a contract that expires within this many days.
ROLL_DAYS = 3

_STATUS_MAP = {
    "PendingSubmit": "submitted", "PreSubmitted": "submitted", "Submitted": "submitted", "ApiPending": "submitted",
    "Filled": "filled", "Cancelled": "cancelled", "ApiCancelled": "cancelled", "PendingCancel": "submitted",
    "Inactive": "rejected",
}


class IBKRBroker:
    """IBKR execution venue (optional dependency ``ib_insync``)."""

    name = "ibkr"

    def __init__(self, db: Optional[Database] = None, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or default_settings
        self._ib: Any = None
        self._marks: dict[str, float] = {}
        self._contracts: dict[str, Any] = {}
        self._trades: dict[str, Any] = {}  # our order id -> ib_insync Trade
        self._connected = False
        self.detail = "not connected"

    # ------------------------------------------------------------------ configuration
    @property
    def host(self) -> str:
        return str(self.settings.get("trading.ibkr.host", "127.0.0.1"))

    @property
    def port(self) -> int:
        return int(self.settings.get("trading.ibkr.port", 7497))

    @property
    def client_id(self) -> int:
        return int(self.settings.get("trading.ibkr.client_id", 7))

    def live_allowed(self) -> bool:
        enabled = self.settings.get("trading.live_enabled", False)
        enabled = enabled if isinstance(enabled, bool) else str(enabled).strip().lower() in ("1", "true", "yes")
        return bool(enabled) and str(self.settings.get("trading.live_ack", "") or "").strip() == LIVE_ACK_PHRASE

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> None:
        if self.port in LIVE_PORTS and not self.live_allowed():
            self.detail = f"port {self.port} is a LIVE port; set trading.live_enabled and live_ack first"
            raise BrokerUnavailable(f"ibkr: {self.detail}")
        try:
            from ib_insync import IB  # type: ignore[import-not-found]
        except ImportError as e:
            self.detail = "ib_insync not installed (pip install ib_insync) and TWS/IB Gateway must be running"
            raise NotInstalled(f"ibkr: {self.detail}") from e
        if self._ib is None:
            self._ib = IB()
        if not self._ib.isConnected():
            try:
                await self._ib.connectAsync(self.host, self.port, clientId=self.client_id, timeout=10)
            except Exception as e:  # noqa: BLE001
                self.detail = f"cannot reach TWS/Gateway at {self.host}:{self.port}: {type(e).__name__}: {e}"
                raise BrokerUnavailable(f"ibkr: {self.detail}") from e
        self._connected = True
        self.detail = f"connected to {self.host}:{self.port} (client {self.client_id})"
        log.info("ibkr %s", self.detail)

    async def close(self) -> None:
        if self._ib is not None and self._ib.isConnected():
            self._ib.disconnect()
        self._connected = False

    async def test(self) -> tuple[bool, str]:
        try:
            await self.connect()
            return True, self.detail
        except BrokerUnavailable as e:
            return False, str(e)

    # ------------------------------------------------------------------ contracts
    @staticmethod
    def pick_front_month(details: list[Any], today: Optional[datetime] = None) -> Any:
        """Choose the nearest contract expiring more than ``ROLL_DAYS`` from ``today``.

        ``details`` are ``ContractDetails`` (anything with ``.contract.lastTradeDateOrContractMonth``).
        """
        today = today or datetime.now(timezone.utc)
        cutoff = (today + timedelta(days=ROLL_DAYS)).strftime("%Y%m%d")
        dated = []
        for d in details:
            exp = str(getattr(d.contract, "lastTradeDateOrContractMonth", "") or "")
            if len(exp) == 6:
                exp += "28"
            if exp and exp >= cutoff:
                dated.append((exp, d.contract))
        if not dated:
            raise BrokerError("no tradable future found")
        dated.sort(key=lambda x: x[0])
        return dated[0][1]

    async def resolve_contract(self, symbol: str) -> Any:
        if symbol in self._contracts:
            return self._contracts[symbol]
        from ib_insync import Future, Stock  # type: ignore[import-not-found]
        if symbol in FUTURE_SPECS:
            root, exchange = FUTURE_SPECS[symbol]
            details = await self._ib.reqContractDetailsAsync(Future(root, exchange=exchange, currency="USD"))
            contract = self.pick_front_month(list(details))
        else:
            contract = Stock(symbol, "SMART", "USD")
            await self._ib.qualifyContractsAsync(contract)
        self._contracts[symbol] = contract
        return contract

    # ------------------------------------------------------------------ Broker API
    async def submit(self, order: Order) -> Order:
        if not self._connected or self._ib is None:
            raise BrokerUnavailable(f"ibkr: not connected ({self.detail})")
        if order.qty <= 0:
            raise OrderRejected("quantity must be positive")
        from ib_insync import LimitOrder, MarketOrder  # type: ignore[import-not-found]
        if not order.id:
            order.id = new_order_id()
        order.broker = self.name
        qty = int(round(order.qty))
        if qty <= 0:
            # Futures trade in whole contracts: a 0.3-contract rebalance must be refused here, not sent to
            # TWS as a 0-lot order that is rejected asynchronously and leaves a dangling 'submitted' row.
            order.status = "rejected"
            order.note = f"quantity {order.qty:g} rounds to zero contracts"
            await self._persist(order)
            raise OrderRejected(order.note)
        contract = await self.resolve_contract(order.symbol)
        action = "BUY" if order.side == "buy" else "SELL"
        ib_order = (LimitOrder(action, qty, float(order.limit_price)) if order.type == "limit" and order.limit_price
                    else MarketOrder(action, qty))
        ib_order.orderRef = order.id
        trade = self._ib.placeOrder(contract, ib_order)
        self._trades[order.id] = trade
        order.status = _STATUS_MAP.get(trade.orderStatus.status, "submitted")  # type: ignore[assignment]
        order.note = f"ibkr {getattr(contract, 'localSymbol', '') or contract.symbol} #{ib_order.orderId}"
        await self._persist(order)
        return order

    async def cancel(self, order_id: str) -> None:
        trade = self._trades.get(order_id)
        if trade is None or self._ib is None:
            return
        self._ib.cancelOrder(trade.order)

    async def order_status(self, order_id: str) -> Optional[Order]:
        """Current state of a working order from the ib_insync Trade object (no network round-trip)."""
        trade = self._trades.get(order_id)
        if trade is None:
            return None
        status = _STATUS_MAP.get(getattr(trade.orderStatus, "status", ""), "submitted")
        order = Order(id=order_id, ts=utcnow(), symbol=str(getattr(trade.contract, "symbol", "") or ""),
                      side="buy" if getattr(trade.order, "action", "BUY") == "BUY" else "sell",
                      qty=float(getattr(trade.order, "totalQuantity", 0) or 0), type="market",
                      broker=self.name, status=status)  # type: ignore[arg-type]
        if status in ("filled", "cancelled", "rejected"):
            self._trades.pop(order_id, None)
        return order

    async def positions(self) -> list[TradingPosition]:
        if not self._connected or self._ib is None:
            return []
        out: list[TradingPosition] = []
        for p in self._ib.positions():
            c = p.contract
            symbol = next((s for s, (root, _) in FUTURE_SPECS.items() if root == c.symbol and c.secType == "FUT"), c.symbol)
            mult = float(getattr(c, "multiplier", "") or 1)
            avg = float(p.avgCost) / mult if mult else float(p.avgCost)
            mark = self._marks.get(symbol, avg)
            out.append(TradingPosition(symbol=symbol, qty=float(p.position), avg_price=avg, market_price=mark,
                                       unrealized_pnl=(mark - avg) * float(p.position) * mult, realized_pnl=0.0))
        return out

    async def _account_value(self, tag: str) -> float:
        rows = await self._ib.accountSummaryAsync()
        for r in rows:
            if r.tag == tag and r.currency in ("USD", "BASE", ""):
                return float(r.value)
        return 0.0

    async def cash(self) -> float:
        if not self._connected:
            return 0.0
        return await self._account_value("TotalCashValue")

    async def equity(self) -> float:
        if not self._connected:
            return 0.0
        return await self._account_value("NetLiquidation")

    async def exposure(self, symbol: str) -> float:
        for p in await self.positions():
            if p.symbol == symbol:
                return p.qty
        return 0.0

    async def mark(self, symbol: str, price: float) -> None:
        if price and price > 0:
            self._marks[symbol] = float(price)

    async def _persist(self, order: Order) -> None:
        if self.db is not None:
            await self.db.upsert_order(order)
        await bus.publish("order", order)


__all__ = ["IBKRBroker", "FUTURE_SPECS", "LIVE_PORTS"]
