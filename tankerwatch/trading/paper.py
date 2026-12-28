"""Internal paper broker: deterministic, realistic fills with slippage and commissions, under the founders' rules.

Fill model
----------
* Market orders fill immediately at the last marked price moved **one tick against** the trader
  (buy at mark + tick, sell at mark - tick).  A market order for a symbol that has no mark yet is
  refused: without a price the cash rule (R1) cannot be verified.
* Limit orders rest until the mark crosses the limit (buy: mark <= limit, sell: mark >= limit)
  and then fill at the limit price (never better, never worse).  The cash rule is re-checked at
  fill time, so a resting buy that cash can no longer cover is rejected instead of filled.
* Commission: ``COMMISSION_PER_UNIT`` ($0 for the cash oil funds; the futures table is kept for valuation
  of legacy rows only).

Accounting model (cash account — founders' rules R1/R2, 2026-12-28)
-------------------------------------------------------------------
Buying debits ``qty x price x multiplier + commission`` from cash; selling credits it.  There is no margin:
``equity = cash + sum(qty x mark x multiplier)``, and cash can never be negative because every order is
checked with :func:`~tankerwatch.trading.risk.check_rules` before it is accepted (R1 never borrow, R2 no
shorts / cash oil funds only, R3 gross exposure <= ``max_gross_pct`` x equity) and the cash guard runs again
at fill time.  Realized P&L is still tracked per position for reporting.

Named accounts
--------------
The broker keeps one independent book per *account* (founders' decision 2026-12-28): ``'bot'`` is
the signal bot's, ``'jeffrey'`` and ``'donald'`` are the founders' practice desks.  Every account
starts with ``starting_cash``; an unknown account name is created on first use.  Marks are shared
(one market), cash / positions / pending orders / equity history are not.  ``Order.account``
selects the book an order trades in.  The rules bind every book alike.

Zero halt (R4)
--------------
If any book's equity reaches zero or its cash goes negative for any reason (bug, bad fill, legacy short
position marked against it), the broker cancels every resting order, sets kv ``trading:halted = 'zero'``,
publishes bus topic ``halt`` and refuses every new order in every book until a founder clears it
(``POST /api/trading/reset_halt`` -> :meth:`clear_zero_halt`).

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
from ..config import Settings, settings as default_settings
from ..db import DEFAULT_ACCOUNT, Database
from ..models import Fill, Order, Portfolio, TradingPosition, utcnow
from .broker import (FUTURES_REJECT_MSG, MARK_PROXY, OrderRejected, commission_for, is_future, is_tradable,
                     multiplier, new_order_id, normalise_tradable, round_to_tick, side_sign, tick_size)
from .risk import ZERO_HALT_KEY, ZERO_HALT_MSG, ZERO_HALT_VALUE, check_rules, clamp_pct

log = logging.getLogger("tankerwatch.trading.paper")

#: Accounts created up front so ``accounts()`` lists them before their first trade.
DEFAULT_ACCOUNTS: tuple[str, ...] = ("bot", "jeffrey", "donald")


def _utc(dt: datetime) -> datetime:
    """``dt`` as an aware UTC datetime (naive values are taken as UTC)."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def active_replay_id() -> Optional[str]:
    """Id of the replay session that owns the clock (``tankerwatch.replay.current_id()``), else ``None``.

    Never raises: the replay module is optional, and an import cycle during start-up must not break a fill.
    """
    try:
        from ..replay import current_id
        return current_id()
    except Exception:  # noqa: BLE001
        return None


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

    def market_value(self, mark: Optional[float]) -> float:
        """Signed market value (qty x mark x multiplier); the entry price stands in while unmarked."""
        if self.qty == 0:
            return 0.0
        px = self.avg_price if mark is None else mark
        return self.qty * px * multiplier(self.symbol)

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

    def market_value(self, marks: dict[str, float]) -> float:
        return sum(p.market_value(marks.get(s)) for s, p in self.positions.items())

    def gross(self, marks: dict[str, float], exclude: Optional[str] = None) -> float:
        """Gross exposure |qty| x mark x multiplier, optionally without one symbol."""
        return sum(abs(p.market_value(marks.get(s))) for s, p in self.positions.items() if s != exclude)

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + self.market_value(marks)

    def held(self, symbol: str) -> float:
        p = self.positions.get(symbol)
        return p.qty if p else 0.0


class PaperBroker:
    """Simulated execution venue backed by SQLite, with one independent book per named account.

    Args:
        db: connected :class:`Database` (orders/fills/equity are persisted through it).
        starting_cash: opening balance of every account when there is no stored history to replay.
        accounts: account names to create up front (``DEFAULT_ACCOUNTS``); others appear on first use.
        settings: where ``trading.max_gross_pct`` / ``max_notional_pct`` / ``tradable`` are read (process default).
    """

    name = "paper"
    EQUITY_THROTTLE = timedelta(minutes=1)

    def __init__(self, db: Database, starting_cash: float = 100_000.0,
                 accounts: Optional[Iterable[str]] = None, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or default_settings
        self.starting_cash = float(starting_cash)
        names = [normalise_account(a) for a in (accounts if accounts is not None else DEFAULT_ACCOUNTS)]
        if DEFAULT_ACCOUNT not in names:
            names.insert(0, DEFAULT_ACCOUNT)
        self._configured: tuple[str, ...] = tuple(dict.fromkeys(names))
        self._books: dict[str, _Book] = {}
        self._marks: dict[str, float] = {}
        self._connected = False
        #: R4: set when any book hit zero equity / negative cash; every submit is refused until cleared.
        self.zero_halted = False
        self.zero_halt_detail = ""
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

    # ------------------------------------------------------------------ rule settings
    @property
    def max_gross_pct(self) -> float:
        return clamp_pct(self.settings.get("trading.max_gross_pct", 1.0), "trading.max_gross_pct")

    @property
    def max_notional_pct(self) -> float:
        return clamp_pct(self.settings.get("trading.max_notional_pct", 1.0), "trading.max_notional_pct")

    @property
    def tradable(self) -> tuple[str, ...]:
        return normalise_tradable(self.settings.get("trading.tradable") or None)

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> None:
        """Rebuild every book from persisted paper orders/fills (idempotent); reload the zero-halt flag."""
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
        self.zero_halted = (await self.db.get_kv(ZERO_HALT_KEY) or "") == ZERO_HALT_VALUE
        if self.zero_halted:
            self.zero_halt_detail = ZERO_HALT_MSG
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
        """Accept ``order`` into its account's book after the founders' rules pass; market orders fill now.

        Raises :class:`OrderRejected` (never a silent rest) when R1-R4 refuse it: futures, non-tradable
        symbol, short sale, not enough cash, over the ceiling, no mark for a market order, or the zero halt.
        """
        if order.qty <= 0:
            raise OrderRejected("quantity must be positive")
        if order.type == "limit" and order.limit_price is None:
            raise OrderRejected("limit order needs limit_price")
        if await self.is_zero_halted():
            raise OrderRejected(self.zero_halt_detail or ZERO_HALT_MSG)
        order.account = normalise_account(order.account)
        book = self._book(order.account)
        sym = str(order.symbol).upper()
        order.symbol = sym
        if is_future(sym):
            raise OrderRejected(FUTURES_REJECT_MSG)
        if not is_tradable(sym, self.tradable):
            raise OrderRejected(f"{sym} is not a tradable instrument (R2: cash oil funds only: {', '.join(self.tradable)})")
        mark = self._marks.get(sym)
        if order.type == "market":
            if mark is None:
                raise OrderRejected(f"no price for {sym} yet; a market order needs a current mark (R1 cash check)")
            fill_price = self._slipped(order, mark)
        else:
            fill_price = float(order.limit_price)
        ok, reason = self._rules(book, sym, order.side, float(order.qty), fill_price)
        if not ok:
            raise OrderRejected(reason)
        if not order.id:
            order.id = new_order_id()
        order.broker = self.name
        order.status = "submitted"
        replay_id = active_replay_id()
        if replay_id and getattr(order, "replay_id", None) is None:
            order.replay_id = replay_id
        await self.db.upsert_order(order)
        await bus.publish("order", order)
        if order.type == "market" and replay_id:
            # Replay rule (SPEC Addendum 3, agreed with Donald): a decision taken during a replay fills at the
            # first stored bar strictly AFTER it, never at a price the trader has already seen. The order
            # rests until :meth:`mark` receives that bar; the cash/short checks run again at fill time.
            book.pending[order.id] = order
            order.note = (order.note + " | " if order.note else "") + "awaiting next replay bar"
            await self.db.upsert_order(order)
            log.info("paper order %s resting until the next replay bar (%s %g %s, account %s, replay %s)",
                     order.id, order.side, order.qty, sym, order.account, replay_id)
        elif order.type == "market":
            await self._fill(book, order, fill_price)
        elif mark is not None and self._crosses(order, mark):
            await self._fill(book, order, fill_price)
        else:
            book.pending[order.id] = order
            log.info("paper order %s resting (%s %s %g %s, account %s)", order.id, order.type, order.side,
                     order.qty, sym, order.account)
        return order

    def _rules(self, book: _Book, symbol: str, side: str, qty: float, fill_price: float) -> tuple[bool, str]:
        """R1-R3 for one prospective fill in ``book``."""
        return check_rules(symbol, side, qty, fill_price, cash=book.cash, held_qty=book.held(symbol),
                           gross_other=book.gross(self._marks, exclude=symbol), equity=book.equity(self._marks),
                           max_gross_pct=self.max_gross_pct, max_notional_pct=self.max_notional_pct,
                           tradable=self.tradable)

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
        """Cash plus the market value of every open position of ``account``."""
        return round(self._book(account).equity(self._marks), 2)

    async def gross_exposure(self, account: str = DEFAULT_ACCOUNT) -> float:
        """Sum of |qty| x mark x multiplier over the open positions of ``account`` (R3 numerator)."""
        return round(self._book(account).gross(self._marks), 2)

    async def exposure(self, symbol: str, account: str = DEFAULT_ACCOUNT) -> float:
        """Signed quantity currently held in ``symbol`` (shares) by ``account``."""
        p = self._book(account).positions.get(symbol)
        return p.qty if p else 0.0

    async def mark(self, symbol: str, price: float, ts: Optional[datetime] = None) -> None:
        """Update the shared mark, fill crossing orders in every book, run the zero-halt check and (throttled)
        snapshot equity.

        ``ts`` is the timestamp of the bar the mark comes from (the bot passes ``PricePoint.ts``). A market
        order resting from a replay fills only at a bar **strictly after** the decision (``order.ts < ts``) and
        the fill records that bar in ``Fill.bar_ts``; without ``ts`` the mark counts as the next bar.
        A mark for a full-size contract also marks the micro priced off it (``MARK_PROXY``: ``CL=F`` -> ``MCL=F``)
        so legacy rows stay valued; nothing can trade them any more (R1).
        """
        if price is None or price <= 0:
            return
        for micro, base in MARK_PROXY.items():
            if base == symbol and micro != symbol:
                await self.mark(micro, price, ts)
        self._marks[symbol] = float(price)
        bar_ts = _utc(ts) if ts is not None else None
        for book in list(self._books.values()):
            for oid, order in list(book.pending.items()):
                if order.symbol != symbol:
                    continue
                if order.type == "market":
                    if bar_ts is not None and _utc(order.ts) >= bar_ts:
                        continue        # this bar was already visible when the order was decided
                    book.pending.pop(oid, None)
                    await self._fill(book, order, self._slipped(order, price), bar_ts=bar_ts)
                elif self._crosses(order, price):
                    book.pending.pop(oid, None)
                    await self._fill(book, order, float(order.limit_price), bar_ts=bar_ts)
            await self._record_equity(book)
        await self._check_zero()

    # ------------------------------------------------------------------ R4 zero halt
    async def is_zero_halted(self) -> bool:
        """True while kv ``trading:halted == 'zero'`` (shared by every PaperBroker and the bot in the process)."""
        if self.zero_halted:
            return True
        try:
            flag = (await self.db.get_kv(ZERO_HALT_KEY) or "") == ZERO_HALT_VALUE
        except Exception as e:  # noqa: BLE001
            log.debug("zero-halt flag unreadable: %s", e)
            return False
        if flag:
            self.zero_halted = True
            self.zero_halt_detail = self.zero_halt_detail or ZERO_HALT_MSG
        return flag

    async def _check_zero(self) -> None:
        """R4: equity <= 0 or cash < 0 in any book -> cancel resting orders, flag kv, publish ``halt``."""
        if self.zero_halted:
            return
        for book in list(self._books.values()):
            eq = book.equity(self._marks)
            has_position = any(p.qty != 0 for p in book.positions.values())
            if book.cash < -1e-6 or (eq <= 0 and (has_position or book.fills > 0)):
                await self.trigger_zero_halt(f"account '{book.account}' equity {eq:,.2f}, cash {book.cash:,.2f}")
                return

    async def trigger_zero_halt(self, detail: str) -> None:
        """Enter the zero halt: kv flag, every resting order cancelled, ``halt`` published, orders refused."""
        self.zero_halted = True
        self.zero_halt_detail = f"{ZERO_HALT_MSG} [{detail}]"
        log.error("ZERO HALT (R4): %s", detail)
        try:
            await self.db.set_kv(ZERO_HALT_KEY, ZERO_HALT_VALUE)
        except Exception as e:  # noqa: BLE001
            log.warning("could not persist zero halt: %s", e)
        for book in list(self._books.values()):
            for oid in list(book.pending):
                await self.cancel(oid)
        await bus.publish("halt", {"reason": ZERO_HALT_VALUE, "detail": detail, "ts": utcnow().isoformat(),
                                   "accounts": [a for a in self._books]})
        await bus.publish("log", {"ts": datetime.now(timezone.utc).isoformat(), "level": "error", "source": "paper",
                                  "text": f"ZERO HALT (R4): {detail}; all trading stopped until reset_halt"})

    async def clear_zero_halt(self) -> None:
        """Founder action (``POST /api/trading/reset_halt``): clear the flag; books are left as they are."""
        self.zero_halted = False
        self.zero_halt_detail = ""
        await self.db.set_kv(ZERO_HALT_KEY, "")
        log.warning("zero halt cleared by operator")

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
                         daily_pnl=await self.day_pnl(key), broker=self.name, account=key,
                         halted=self.zero_halted, halt_reason=self.zero_halt_detail if self.zero_halted else "")

    async def accounts(self) -> list[dict[str, Any]]:
        """``[{account, equity, cash, day_pnl, positions_count, gross_exposure, gross_pct, over_cap}]`` per account.

        ``over_cap`` is the R3 warning for manual desks (the bot's book trims itself).
        """
        out = []
        cap = self.max_gross_pct
        for key in self.account_names():
            book = self._books[key]
            equity = await self.equity(key)
            gross = await self.gross_exposure(key)
            pct = round(gross / equity, 4) if equity > 0 else (0.0 if gross == 0 else 1.0)
            out.append({"account": key, "equity": equity, "cash": await self.cash(key),
                        "day_pnl": await self.day_pnl(key),
                        "positions_count": sum(1 for p in book.positions.values() if p.qty != 0),
                        "gross_exposure": gross, "gross_pct": pct, "over_cap": gross > cap * max(equity, 0.0) + 1e-6,
                        "zero_halted": self.zero_halted})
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
        """Cash accounting: a buy spends ``qty x price x mult`` (+ commission), a sell receives it (- commission)."""
        pos = book.positions.setdefault(fill.symbol, _PositionState(fill.symbol))
        pos.apply_fill(fill.side, fill.qty, fill.price)
        book.cash -= side_sign(fill.side) * fill.qty * fill.price * multiplier(fill.symbol) + fill.commission
        book.commissions_paid += fill.commission
        book.fills += 1

    async def _fill(self, book: _Book, order: Order, price: float, bar_ts: Optional[datetime] = None) -> None:
        fee = commission_for(order.symbol, order.qty)
        if order.side == "buy":
            cost = order.qty * price * multiplier(order.symbol) + fee
            if cost > book.cash + 1e-6:
                # Belt and braces (R1): a resting limit that cash can no longer cover is rejected, never filled.
                order.status = "rejected"
                order.note = (order.note + " | " if order.note else "") + \
                    f"fill refused: cost ${cost:,.2f} exceeds cash ${book.cash:,.2f} (R1: never borrow)"
                await self.db.upsert_order(order)
                await bus.publish("order", order)
                log.warning("paper fill REFUSED [%s] %s %g %s @ %.4f: cash %.2f < cost %.2f (R1)", book.account,
                            order.side, order.qty, order.symbol, price, book.cash, cost)
                return
        elif order.qty > book.held(order.symbol) + 1e-9:
            order.status = "rejected"
            order.note = (order.note + " | " if order.note else "") + \
                f"fill refused: sell {order.qty:g} exceeds {max(book.held(order.symbol), 0):g} held (R2: no shorts)"
            await self.db.upsert_order(order)
            await bus.publish("order", order)
            log.warning("paper fill REFUSED [%s] %s %g %s: would go short (R2)", book.account, order.side, order.qty,
                        order.symbol)
            return
        extra: dict[str, Any] = {}
        if bar_ts is not None and "bar_ts" in getattr(Fill, "model_fields", {}):
            extra["bar_ts"] = bar_ts
        if getattr(order, "replay_id", None) and "replay_id" in getattr(Fill, "model_fields", {}):
            extra["replay_id"] = order.replay_id
        fill = Fill(order_id=order.id, ts=utcnow(), symbol=order.symbol, side=order.side, qty=order.qty,
                    price=price, commission=fee, account=book.account, **extra)
        self._apply_fill(book, fill)
        order.status = "filled"
        await self.db.add_fill(fill)
        await self.db.upsert_order(order)
        await bus.publish("fill", fill)
        await bus.publish("order", order)
        log.info("paper fill [%s] %s %g %s @ %.4f (comm %.2f) cash now %.2f", book.account, order.side, order.qty,
                 order.symbol, price, fill.commission, book.cash)
        await self._record_equity(book, force=True)

    async def _record_equity(self, book: _Book, force: bool = False) -> None:
        now = utcnow()
        if not force and book.last_equity_ts and now - book.last_equity_ts < self.EQUITY_THROTTLE:
            return
        book.last_equity_ts = now
        await self.db.add_equity(now, round(book.equity(self._marks), 2), round(book.cash, 2), account=book.account)


__all__ = ["PaperBroker", "DEFAULT_ACCOUNTS", "normalise_account"]
