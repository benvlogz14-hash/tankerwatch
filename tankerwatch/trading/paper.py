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

Named accounts
--------------
The broker keeps one independent book per *account* (founders' decision 2026-12-28): ``'bot'`` is
the signal bot's, ``'jeffrey'`` and ``'donald'`` are the founders' practice desks.  Every account
starts with ``starting_cash``; an unknown account name is created on first use.  Marks are shared
(one market), cash / positions / pending orders / equity history are not.  ``Order.account``
selects the book an order trades in.

Persistence
-----------
Orders and fills are written through :class:`~tankerwatch.db.Database` with their ``account``.
``connect()`` replays every stored paper fill into its account's book so cash, positions and
realized P&L survive restarts.  Equity snapshots go to ``equity_curve`` (keyed by account and
timestamp) at most once per minute per account, plus one forced row after every fill.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from ..bus import bus
from ..db import DEFAULT_ACCOUNT, Database
from ..models import Fill, Order, Portfolio, TradingPosition, utcnow
from .broker import (MARK_PROXY, OrderRejected, commission_for, multiplier, new_order_id, round_to_tick,
                     side_sign, tick_size)

log = logging.getLogger("tankerwatch.trading.paper")

#: Accounts created up front so ``accounts()`` lists them before their first trade.
DEFAULT_ACCOUNTS: tuple[str, ...] = ("bot", "jeffrey", "donald")


def normalise_account(name: Optional[str]) -> str:
    """Canonical account key: trimmed, lower-case, never empty."""
    s = str(name or "").strip().lower()
    return s or DEFAULT_ACCOUNT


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
    """One account's state. Marks live on the broker (shared by every book)."""

    account: str
    cash: float
    positions: dict[str, _PositionState] = field(default_factory=dict)
    pending: dict[str, Order] = field(default_factory=dict)
    commissions_paid: float = 0.0
    fills: int = 0
    last_equity_ts: Optional[datetime] = None

    def unrealized(self, marks: dict[str, float]) -> float:
        return sum(p.unrealized(marks.get(s)) for s, p in self.positions.items())

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + self.unrealized(marks)


class PaperBroker:
    """Simulated execution venue backed by SQLite, with one independent book per named account.

    Args:
        db: connected :class:`Database` (orders/fills/equity are persisted through it).
        starting_cash: opening balance of every account when there is no stored history to replay.
        accounts: account names to create up front (``DEFAULT_ACCOUNTS``); others appear on first use.
    """

    name = "paper"
    EQUITY_THROTTLE = timedelta(minutes=1)

    def __init__(self, db: Database, starting_cash: float = 100_000.0,
                 accounts: Optional[Iterable[str]] = None) -> None:
        self.db = db
        self.starting_cash = float(starting_cash)
        names = [normalise_account(a) for a in (accounts if accounts is not None else DEFAULT_ACCOUNTS)]
        if DEFAULT_ACCOUNT not in names:
            names.insert(0, DEFAULT_ACCOUNT)
        self._configured: tuple[str, ...] = tuple(dict.fromkeys(names))
        self._books: dict[str, _Book] = {}
        self._marks: dict[str, float] = {}
        self._connected = False
        self._fresh_books()

    def _fresh_books(self) -> None:
        self._books = {a: _Book(account=a, cash=self.starting_cash) for a in self._configured}

    def _book(self, account: Optional[str]) -> _Book:
        """Book for ``account`` (created at ``starting_cash`` on first use)."""
        key = normalise_account(account)
        book = self._books.get(key)
        if book is None:
            book = self._books[key] = _Book(account=key, cash=self.starting_cash)
            log.info("paper account '%s' opened with %.2f", key, self.starting_cash)
        return book

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> None:
        """Rebuild every book from persisted paper orders/fills (idempotent)."""
        self._fresh_books()
        orders = {o.id: o for o in await self.db.orders(limit=100_000, account=None) if o.broker == self.name}
        for f in await self.db.fills(limit=1_000_000, account=None):
            o = orders.get(f.order_id)
            if o is None:
                continue
            account = normalise_account(f.account or o.account)
            self._apply_fill(self._book(account), f)
        for o in orders.values():
            if o.status == "submitted":
                self._book(o.account).pending[o.id] = o
        self._connected = True
        for book in self._books.values():
            log.info("paper account '%s' ready: cash=%.2f positions=%d pending=%d", book.account, book.cash,
                     sum(1 for p in book.positions.values() if p.qty), len(book.pending))

    async def reset(self, account: Optional[str] = None) -> None:
        """Forget in-memory state for ``account`` (every account when None).

        The caller is responsible for wiping the tables (:meth:`Database.clear_trading`).
        """
        if account is None:
            self._fresh_books()
            return
        key = normalise_account(account)
        self._books[key] = _Book(account=key, cash=self.starting_cash)

    # ------------------------------------------------------------------ Broker API
    async def submit(self, order: Order) -> Order:
        """Accept ``order`` into its account's book; market orders fill now if a mark exists, limits rest."""
        if order.qty <= 0:
            raise OrderRejected("quantity must be positive")
        if order.type == "limit" and order.limit_price is None:
            raise OrderRejected("limit order needs limit_price")
        if not order.id:
            order.id = new_order_id()
        order.account = normalise_account(order.account)
        order.broker = self.name
        order.status = "submitted"
        book = self._book(order.account)
        await self.db.upsert_order(order)
        await bus.publish("order", order)
        mark = self._marks.get(order.symbol)
        if order.type == "market" and mark is not None:
            await self._fill(book, order, self._slipped(order, mark))
        elif order.type == "limit" and mark is not None and self._crosses(order, mark):
            await self._fill(book, order, float(order.limit_price))
        else:
            book.pending[order.id] = order
            log.info("paper order %s resting (%s %s %g %s, account %s)", order.id, order.type, order.side,
                     order.qty, order.symbol, order.account)
        return order

    async def cancel(self, order_id: str) -> None:
        for book in self._books.values():
            order = book.pending.pop(order_id, None)
            if order is not None:
                order.status = "cancelled"
                await self.db.upsert_order(order)
                await bus.publish("order", order)
                return

    async def order_status(self, order_id: str) -> Optional[Order]:
        """Current state of an order: the resting copy if it is still pending in any book, else the stored row."""
        for book in self._books.values():
            pending = book.pending.get(order_id)
            if pending is not None:
                return pending
        for o in await self.db.orders(limit=10_000, account=None):
            if o.id == order_id:
                return o
        return None

    async def positions(self, account: str = DEFAULT_ACCOUNT) -> list[TradingPosition]:
        book = self._book(account)
        return [p.snapshot(self._marks.get(s)) for s, p in sorted(book.positions.items()) if p.qty != 0]

    async def cash(self, account: str = DEFAULT_ACCOUNT) -> float:
        return round(self._book(account).cash, 2)

    async def equity(self, account: str = DEFAULT_ACCOUNT) -> float:
        """Cash plus unrealized P&L across all open positions of ``account``."""
        return round(self._book(account).equity(self._marks), 2)

    async def exposure(self, symbol: str, account: str = DEFAULT_ACCOUNT) -> float:
        """Signed quantity currently held in ``symbol`` (contracts or shares) by ``account``."""
        p = self._book(account).positions.get(symbol)
        return p.qty if p else 0.0

    async def mark(self, symbol: str, price: float) -> None:
        """Update the shared mark, fill crossing orders in every book and (throttled) snapshot equity.

        A mark for a full-size contract also marks the micro priced off it (``MARK_PROXY``: ``CL=F`` -> ``MCL=F``),
        so a resting ``MCL=F`` market order fills on the next ``CL=F`` tick and is valued with its own multiplier.
        """
        if price is None or price <= 0:
            return
        for micro, base in MARK_PROXY.items():
            if base == symbol and micro != symbol:
                await self.mark(micro, price)
        self._marks[symbol] = float(price)
        for book in list(self._books.values()):
            for oid, order in list(book.pending.items()):
                if order.symbol != symbol:
                    continue
                if order.type == "market":
                    book.pending.pop(oid, None)
                    await self._fill(book, order, self._slipped(order, price))
                elif self._crosses(order, price):
                    book.pending.pop(oid, None)
                    await self._fill(book, order, float(order.limit_price))
            await self._record_equity(book)

    # ------------------------------------------------------------------ accounts
    def account_names(self) -> list[str]:
        """Known accounts: the configured ones first, then any created on first use."""
        return list(self._books.keys())

    async def day_pnl(self, account: str = DEFAULT_ACCOUNT) -> float:
        """Equity now minus the last equity recorded before today's (simulated) UTC midnight.

        An account with no history before today started the day at ``starting_cash``.
        """
        now = utcnow()
        day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
        ref = await self.db.equity_before(day_start, account=normalise_account(account))
        if ref is None:
            ref = self.starting_cash
        return round(await self.equity(account) - ref, 2)

    async def portfolio(self, account: str = DEFAULT_ACCOUNT) -> Portfolio:
        """Portfolio snapshot of one account (the bot fills in ``bot_running``/``halted`` for its own)."""
        key = normalise_account(account)
        positions = await self.positions(key)
        return Portfolio(ts=utcnow(), cash=await self.cash(key), equity=await self.equity(key), positions=positions,
                         daily_pnl=await self.day_pnl(key), broker=self.name, account=key)

    async def accounts(self) -> list[dict[str, Any]]:
        """``[{account, equity, cash, day_pnl, positions_count}]`` for every known account."""
        out = []
        for key in self.account_names():
            book = self._books[key]
            out.append({"account": key, "equity": await self.equity(key), "cash": await self.cash(key),
                        "day_pnl": await self.day_pnl(key),
                        "positions_count": sum(1 for p in book.positions.values() if p.qty != 0)})
        return out

    # ------------------------------------------------------------------ extras used by the bot/UI
    @property
    def marks(self) -> dict[str, float]:
        return dict(self._marks)

    @property
    def pending_orders(self) -> list[Order]:
        return [o for b in self._books.values() for o in b.pending.values()]

    @property
    def commissions_paid(self) -> float:
        return round(sum(b.commissions_paid for b in self._books.values()), 2)

    @property
    def realized_pnl(self) -> float:
        return round(sum(p.realized_pnl for b in self._books.values() for p in b.positions.values()), 2)

    async def record_equity(self, force: bool = False, account: Optional[str] = None) -> None:
        """Write an equity snapshot for ``account`` (all accounts when None), honouring the throttle unless ``force``."""
        books = [self._book(account)] if account is not None else list(self._books.values())
        for book in books:
            await self._record_equity(book, force=force)

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _crosses(order: Order, mark: float) -> bool:
        lim = float(order.limit_price)  # type: ignore[arg-type]
        return mark <= lim if order.side == "buy" else mark >= lim

    @staticmethod
    def _slipped(order: Order, mark: float) -> float:
        """Market fill price: one tick against the trade direction."""
        return round_to_tick(order.symbol, mark + side_sign(order.side) * tick_size(order.symbol))

    @staticmethod
    def _apply_fill(book: _Book, fill: Fill) -> None:
        pos = book.positions.setdefault(fill.symbol, _PositionState(fill.symbol))
        realized = pos.apply_fill(fill.side, fill.qty, fill.price)
        book.cash += realized - fill.commission
        book.commissions_paid += fill.commission
        book.fills += 1

    async def _fill(self, book: _Book, order: Order, price: float) -> None:
        fill = Fill(order_id=order.id, ts=utcnow(), symbol=order.symbol, side=order.side, qty=order.qty,
                    price=price, commission=commission_for(order.symbol, order.qty), account=book.account)
        self._apply_fill(book, fill)
        order.status = "filled"
        await self.db.add_fill(fill)
        await self.db.upsert_order(order)
        await bus.publish("fill", fill)
        await bus.publish("order", order)
        log.info("paper fill [%s] %s %g %s @ %.4f (comm %.2f)", book.account, order.side, order.qty, order.symbol,
                 price, fill.commission)
        await self._record_equity(book, force=True)

    async def _record_equity(self, book: _Book, force: bool = False) -> None:
        now = utcnow()
        if not force and book.last_equity_ts and now - book.last_equity_ts < self.EQUITY_THROTTLE:
            return
        book.last_equity_ts = now
        await self.db.add_equity(now, round(book.equity(self._marks), 2), round(book.cash, 2), account=book.account)


__all__ = ["PaperBroker", "DEFAULT_ACCOUNTS", "normalise_account"]
