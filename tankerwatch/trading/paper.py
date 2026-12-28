"""Internal paper broker: deterministic, realistic fills with slippage and commissions.

Fill model
----------
* Market orders fill immediately at the last marked price moved **one tick against** the trader
  (buy at mark + tick, sell at mark - tick).  If no mark exists yet the order waits and fills on
  the first ``mark()`` for that symbol.
* Limit orders rest until the mark crosses the limit (buy: mark <= limit, sell: mark >= limit)
  and then fill at the limit price (never better, never worse).
* Commission: ``COMMISSION_PER_UNIT`` ($2.50 per futures contract, $0 for ETFs).

Accounting model (margin style, applied uniformly to futures and ETFs)
-----------------------------------------------------------------------
Cash changes only by realized P&L and commissions; opening a position does not "spend" cash.
``equity = cash + sum(unrealized)``, where ``unrealized = (mark - avg_price) * qty * multiplier``.
For ETFs this is numerically identical to the classic ``cash + market_value`` formulation.

Persistence
-----------
Orders and fills are written through :class:`~tankerwatch.db.Database`.  ``connect()`` replays
every stored paper fill so cash, positions and realized P&L survive restarts.  Equity snapshots go
to ``equity_curve`` at most once per minute.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from ..bus import bus
from ..db import Database
from ..models import Fill, Order, TradingPosition, utcnow
from .broker import (OrderRejected, commission_for, multiplier, new_order_id, round_to_tick, side_sign,
                     tick_size)

log = logging.getLogger("tankerwatch.trading.paper")


@dataclass
class _PositionState:
    """Mutable per-symbol book: signed quantity, average entry and realized P&L."""

    symbol: str
    qty: float = 0.0
    avg_price: float = 0.0
    realized_pnl: float = 0.0

    def apply_fill(self, side: str, qty: float, price: float) -> float:
        """Apply a fill and return the realized P&L it produced (before commission)."""
        mult = multiplier(self.symbol)
        signed = side_sign(side) * qty
        realized = 0.0
        if self.qty == 0 or (self.qty > 0) == (signed > 0):
            # Opening or adding: volume-weighted average price.
            total = self.qty + signed
            if total != 0:
                self.avg_price = (self.avg_price * abs(self.qty) + price * abs(signed)) / abs(total)
            self.qty = total
        else:
            # Reducing, closing or reversing.
            closing = min(abs(signed), abs(self.qty))
            direction = 1 if self.qty > 0 else -1
            realized = (price - self.avg_price) * closing * direction * mult
            remainder = abs(signed) - closing
            self.qty += signed
            if remainder > 0:
                # Reversed through zero: the leftover opens a new position at the fill price.
                self.avg_price = price
            elif self.qty == 0:
                self.avg_price = 0.0
        self.realized_pnl += realized
        return realized

    def unrealized(self, mark: Optional[float]) -> float:
        if mark is None or self.qty == 0:
            return 0.0
        return (mark - self.avg_price) * self.qty * multiplier(self.symbol)

    def snapshot(self, mark: Optional[float]) -> TradingPosition:
        return TradingPosition(symbol=self.symbol, qty=self.qty, avg_price=round(self.avg_price, 6),
                               market_price=float(mark if mark is not None else self.avg_price),
                               unrealized_pnl=round(self.unrealized(mark), 2),
                               realized_pnl=round(self.realized_pnl, 2))


@dataclass
class _Book:
    cash: float
    positions: dict[str, _PositionState] = field(default_factory=dict)
    marks: dict[str, float] = field(default_factory=dict)
    pending: dict[str, Order] = field(default_factory=dict)
    commissions_paid: float = 0.0
    fills: int = 0


class PaperBroker:
    """Simulated execution venue backed by SQLite.

    Args:
        db: connected :class:`Database` (orders/fills/equity are persisted through it).
        starting_cash: opening balance used when there is no stored history to replay.
    """

    name = "paper"
    EQUITY_THROTTLE = timedelta(minutes=1)

    def __init__(self, db: Database, starting_cash: float = 100_000.0) -> None:
        self.db = db
        self.starting_cash = float(starting_cash)
        self._book = _Book(cash=self.starting_cash)
        self._connected = False
        self._last_equity_ts: Optional[datetime] = None

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> None:
        """Rebuild the book from persisted paper orders/fills (idempotent)."""
        self._book = _Book(cash=self.starting_cash)
        orders = {o.id: o for o in await self.db.orders(limit=100_000) if o.broker == self.name}
        for f in await self.db.fills(limit=1_000_000):
            if f.order_id in orders:
                self._apply_fill(f, persist=False)
        for o in orders.values():
            if o.status == "submitted":
                self._book.pending[o.id] = o
        self._connected = True
        log.info("paper broker ready: cash=%.2f positions=%d pending=%d",
                 self._book.cash, sum(1 for p in self._book.positions.values() if p.qty), len(self._book.pending))

    async def reset(self) -> None:
        """Forget all in-memory state (the caller is responsible for wiping the tables)."""
        self._book = _Book(cash=self.starting_cash)
        self._last_equity_ts = None

    # ------------------------------------------------------------------ Broker API
    async def submit(self, order: Order) -> Order:
        """Accept ``order``; market orders fill now if a mark exists, limit orders rest."""
        if order.qty <= 0:
            raise OrderRejected("quantity must be positive")
        if order.type == "limit" and order.limit_price is None:
            raise OrderRejected("limit order needs limit_price")
        if not order.id:
            order.id = new_order_id()
        order.broker = self.name
        order.status = "submitted"
        await self.db.upsert_order(order)
        await bus.publish("order", order)
        mark = self._book.marks.get(order.symbol)
        if order.type == "market" and mark is not None:
            await self._fill(order, self._slipped(order, mark))
        elif order.type == "limit" and mark is not None and self._crosses(order, mark):
            await self._fill(order, float(order.limit_price))
        else:
            self._book.pending[order.id] = order
            log.info("paper order %s resting (%s %s %g %s)", order.id, order.type, order.side, order.qty, order.symbol)
        return order

    async def cancel(self, order_id: str) -> None:
        order = self._book.pending.pop(order_id, None)
        if order is None:
            return
        order.status = "cancelled"
        await self.db.upsert_order(order)
        await bus.publish("order", order)

    async def order_status(self, order_id: str) -> Optional[Order]:
        """Current state of an order: the resting copy if it is still pending, else the stored row."""
        pending = self._book.pending.get(order_id)
        if pending is not None:
            return pending
        for o in await self.db.orders(limit=10_000):
            if o.id == order_id:
                return o
        return None

    async def positions(self) -> list[TradingPosition]:
        return [p.snapshot(self._book.marks.get(s)) for s, p in sorted(self._book.positions.items()) if p.qty != 0]

    async def cash(self) -> float:
        return round(self._book.cash, 2)

    async def equity(self) -> float:
        """Cash plus unrealized P&L across all open positions."""
        unreal = sum(p.unrealized(self._book.marks.get(s)) for s, p in self._book.positions.items())
        return round(self._book.cash + unreal, 2)

    async def exposure(self, symbol: str) -> float:
        """Signed quantity currently held in ``symbol`` (contracts or shares)."""
        p = self._book.positions.get(symbol)
        return p.qty if p else 0.0

    async def mark(self, symbol: str, price: float) -> None:
        """Update the mark, fill any crossing orders and (throttled) snapshot equity."""
        if price is None or price <= 0:
            return
        self._book.marks[symbol] = float(price)
        for oid, order in list(self._book.pending.items()):
            if order.symbol != symbol:
                continue
            if order.type == "market":
                self._book.pending.pop(oid, None)
                await self._fill(order, self._slipped(order, price))
            elif self._crosses(order, price):
                self._book.pending.pop(oid, None)
                await self._fill(order, float(order.limit_price))
        await self._record_equity()

    # ------------------------------------------------------------------ extras used by the bot/UI
    @property
    def marks(self) -> dict[str, float]:
        return dict(self._book.marks)

    @property
    def pending_orders(self) -> list[Order]:
        return list(self._book.pending.values())

    @property
    def commissions_paid(self) -> float:
        return round(self._book.commissions_paid, 2)

    @property
    def realized_pnl(self) -> float:
        return round(sum(p.realized_pnl for p in self._book.positions.values()), 2)

    async def record_equity(self, force: bool = False) -> None:
        """Write an equity snapshot (respecting the one-per-minute throttle unless ``force``)."""
        await self._record_equity(force=force)

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _crosses(order: Order, mark: float) -> bool:
        lim = float(order.limit_price)  # type: ignore[arg-type]
        return mark <= lim if order.side == "buy" else mark >= lim

    @staticmethod
    def _slipped(order: Order, mark: float) -> float:
        """Market fill price: one tick against the trade direction."""
        return round_to_tick(order.symbol, mark + side_sign(order.side) * tick_size(order.symbol))

    def _apply_fill(self, fill: Fill, persist: bool) -> None:
        pos = self._book.positions.setdefault(fill.symbol, _PositionState(fill.symbol))
        realized = pos.apply_fill(fill.side, fill.qty, fill.price)
        self._book.cash += realized - fill.commission
        self._book.commissions_paid += fill.commission
        self._book.fills += 1

    async def _fill(self, order: Order, price: float) -> None:
        fill = Fill(order_id=order.id, ts=utcnow(), symbol=order.symbol, side=order.side, qty=order.qty,
                    price=price, commission=commission_for(order.symbol, order.qty))
        self._apply_fill(fill, persist=True)
        order.status = "filled"
        await self.db.add_fill(fill)
        await self.db.upsert_order(order)
        await bus.publish("fill", fill)
        await bus.publish("order", order)
        log.info("paper fill %s %g %s @ %.4f (comm %.2f)", order.side, order.qty, order.symbol, price, fill.commission)
        await self._record_equity(force=True)

    async def _record_equity(self, force: bool = False) -> None:
        now = utcnow()
        if not force and self._last_equity_ts and now - self._last_equity_ts < self.EQUITY_THROTTLE:
            return
        self._last_equity_ts = now
        await self.db.add_equity(now, await self.equity(), await self.cash())


__all__ = ["PaperBroker"]
