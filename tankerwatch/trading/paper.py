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

Named accounts, one book per (account, replay)
----------------------------------------------
The broker keeps one independent book per *account* (founders' decision 2026-12-28): ``'bot'`` is the signal
bot's, ``'jeffrey'`` and ``'donald'`` are the founders' practice desks.  Every account starts with
``starting_cash``; an unknown account name is created on first use.  ``Order.account`` selects the book an
order trades in.  The rules bind every book alike.

**Books are partitioned by replay** (Donald's finding 3, PR #20): the key of a book is ``(account, replay_id)``
with ``replay_id = tankerwatch.replay.current_id()`` at submit / mark time (``None`` outside a replay).  While a
replay runs every account trades a *fresh* book opened at ``starting_cash`` with no positions, kept entirely
apart from the practice books (``replay_id`` ``None``); the practice books are not touched by replay trades,
are not marked with replay prices and come back untouched when the replay ends.  Marks are partitioned the
same way (a replay book is valued at replayed prices only, never at today's).  ``positions()``, ``cash()``,
``equity()``, ``portfolio()`` and ``accounts()`` answer for the *active* book (the running replay's, else the
practice book); :meth:`portfolio_for` addresses any book explicitly (replay scoring).

Replay fills (finding 10)
-------------------------
During a replay a market order rests until the first bar strictly after the decision (``mark(..., ts=bar.ts)``).
A resting order is only ever filled while its ``replay_id`` equals the current one (``None`` outside a replay):
a practice order never fills at a replayed price, and an order left over from a replay that has ended is
cancelled (``status 'cancelled'``, note ``replay ended``) instead of filling at a practice price.
:meth:`cancel_replay_orders` does that eagerly at replay end (registered with ``replay.register_end_hook`` when
that exists; ``on_replay_end(db, replay_id)`` is the module-level entry point for the replay engine).

Zero halt (R4)
--------------
If a *practice* book's equity reaches zero or its cash goes negative for any reason (bug, bad fill, legacy
short position marked against it), the broker sets kv ``trading:halted = 'zero'``, cancels every resting order,
**closes every long position of every practice book** (a market sell at the current mark, recorded as a filled
``halt-…`` order with note ``zero halt (R4): flatten, position closed``; a legacy short cannot be bought back under R1/R2
and a symbol without a mark is left and logged), publishes bus topic ``halt`` and refuses every new order in
every book until a founder clears it (``POST /api/trading/reset_halt`` with ``{"confirm": "RESET"}`` ->
:meth:`clear_zero_halt`).  The same condition in a *replay* book halts the
**replay** (its resting orders are cancelled, ``halt`` is published with the ``replay_id`` and the session is
stopped with reason ``zero``); the practice accounts and the kv flag are left alone.

Persistence
-----------
Orders and fills are written through :class:`~tankerwatch.db.Database` with their ``account`` and ``replay_id``.
``connect()`` replays every stored paper fill into its ``(account, replay_id)`` book so cash, positions and
realized P&L survive restarts.  Equity snapshots go to ``equity_curve`` (keyed by account and timestamp, carrying
``replay_id``) at most once per minute per book, plus one forced row after every fill.
"""
from __future__ import annotations

import asyncio
import logging
import math
import weakref
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from ..bus import bus
from ..config import Settings, settings as default_settings
from ..db import ACTIVE_REPLAY, ANY_REPLAY, DEFAULT_ACCOUNT, Database
from ..models import Fill, Order, Portfolio, TradingPosition, utcnow
from .broker import (FUTURES_REJECT_MSG, MARK_PROXY, OrderRejected, commission_for, is_future, is_tradable,
                     multiplier, new_order_id, normalise_tradable, round_to_tick, side_sign, tick_size)
from .risk import ZERO_HALT_KEY, ZERO_HALT_MSG, ZERO_HALT_VALUE, check_rules, clamp_pct

log = logging.getLogger("tankerwatch.trading.paper")

#: Accounts created up front so ``accounts()`` lists them before their first trade.
DEFAULT_ACCOUNTS: tuple[str, ...] = ("bot", "jeffrey", "donald")
#: Note appended to an order cancelled because its replay ended (finding 10).
REPLAY_ENDED_NOTE = "replay ended"
#: Order statuses that count as resting.
RESTING_STATUSES: tuple[str, ...] = ("new", "submitted", "partial")

#: Note on a limit order cancelled because its limit price is unusable (NULL in SQLite, NaN, inf, <= 0).
BAD_LIMIT_NOTE = "cancelled: limit_price is not a positive finite number"


def limit_of(order: Order) -> Optional[float]:
    """``order.limit_price`` as a positive finite float, or ``None`` when it is missing, NULL, NaN, inf or <= 0."""
    try:
        lim = float(order.limit_price)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return lim if math.isfinite(lim) and lim > 0 else None


#: Every PaperBroker alive in the process (the replay-end hook cancels resting replay orders in all of them).
_instances: "weakref.WeakSet[PaperBroker]" = weakref.WeakSet()
_hook_registered = False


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


def _resolve(replay_id: Optional[str]) -> Optional[str]:
    """``ACTIVE_REPLAY`` -> the running replay's id (``None`` outside a replay); anything else as given."""
    return active_replay_id() if replay_id == ACTIVE_REPLAY else replay_id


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
    """One ``(account, replay_id)`` book. Marks live on the broker, partitioned by ``replay_id``."""

    account: str
    cash: float
    replay_id: Optional[str] = None
    positions: dict[str, _PositionState] = field(default_factory=dict)
    pending: dict[str, Order] = field(default_factory=dict)
    commissions_paid: float = 0.0
    fills: int = 0
    last_equity_ts: Optional[datetime] = None

    @property
    def key(self) -> tuple[str, Optional[str]]:
        return (self.account, self.replay_id)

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
    """Simulated execution venue backed by SQLite, with one independent book per named account and replay.

    Args:
        db: connected :class:`Database` (orders/fills/equity are persisted through it).
        starting_cash: opening balance of every book when there is no stored history to replay
            (``trading.paper_start_cash`` overrides it when set).
        accounts: account names to create up front (``DEFAULT_ACCOUNTS``); others appear on first use.
        settings: where ``trading.max_gross_pct`` / ``max_notional_pct`` / ``tradable`` are read (process default).
    """

    name = "paper"
    EQUITY_THROTTLE = timedelta(minutes=1)

    def __init__(self, db: Database, starting_cash: float = 100_000.0,
                 accounts: Optional[Iterable[str]] = None, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or default_settings
        override = self.settings.get("trading.paper_start_cash", None)
        try:
            self.starting_cash = float(override) if override not in (None, "") else float(starting_cash)
        except (TypeError, ValueError):
            self.starting_cash = float(starting_cash)
        names = [normalise_account(a) for a in (accounts if accounts is not None else DEFAULT_ACCOUNTS)]
        if DEFAULT_ACCOUNT not in names:
            names.insert(0, DEFAULT_ACCOUNT)
        self._configured: tuple[str, ...] = tuple(dict.fromkeys(names))
        self._books: dict[tuple[str, Optional[str]], _Book] = {}
        #: marks per replay partition: ``None`` = the practice market, ``<replay_id>`` = that replay's prices.
        self._marks_by: dict[Optional[str], dict[str, float]] = {None: {}}
        self._connected = False
        #: R4: set when any practice book hit zero equity / negative cash; every submit is refused until cleared.
        self.zero_halted = False
        self.zero_halt_detail = ""
        #: replays already halted for R4 (so one is stopped once, whatever marks still arrive).
        self._replays_halted: set[str] = set()
        self._fresh_books()
        _instances.add(self)

    def _fresh_books(self) -> None:
        self._books = {(a, None): _Book(account=a, cash=self.starting_cash) for a in self._configured}

    def _book(self, account: Optional[str], replay_id: Optional[str] = ACTIVE_REPLAY) -> _Book:
        """Book of ``(account, replay_id)``, created at ``starting_cash`` on first use.

        ``replay_id`` defaults to the active partition (the running replay's id, ``None`` outside a replay): a
        new replay id therefore always means a fresh book with ``starting_cash`` and no positions.
        """
        key = (normalise_account(account), _resolve(replay_id))
        book = self._books.get(key)
        if book is None:
            book = self._books[key] = _Book(account=key[0], cash=self.starting_cash, replay_id=key[1])
            log.info("paper account '%s' opened with %.2f%s", key[0], self.starting_cash,
                     f" for replay {key[1]}" if key[1] else "")
        return book

    def _marks_for(self, replay_id: Optional[str] = ACTIVE_REPLAY) -> dict[str, float]:
        rid = _resolve(replay_id)
        return self._marks_by.setdefault(rid, {})

    def _books_in(self, replay_id: Optional[str]) -> list[_Book]:
        """Every book of one partition (``replay_id`` already resolved)."""
        return [b for b in self._books.values() if b.replay_id == replay_id]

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
        """Rebuild every ``(account, replay_id)`` book from persisted paper orders/fills (idempotent); reload the
        zero-halt flag; register the replay-end hook (finding 10) when the replay module offers one."""
        self._fresh_books()
        orders = {o.id: o for o in await self.db.orders(limit=100_000, account=None, replay_id=ANY_REPLAY)
                  if o.broker == self.name}
        for f in await self.db.fills(limit=1_000_000, account=None, replay_id=ANY_REPLAY):
            o = orders.get(f.order_id)
            if o is None:
                continue
            account = normalise_account(f.account or o.account)
            rid = getattr(f, "replay_id", None) or getattr(o, "replay_id", None)
            self._apply_fill(self._book(account, rid), f)
        for o in orders.values():
            if o.status not in RESTING_STATUSES:
                continue
            if o.type == "limit" and limit_of(o) is None:
                # a resting limit whose price is NULL/NaN (a poison order from before validation) would make
                # every mark() of its symbol raise; cancel it on the ledger instead of loading it (R3/R4 depend
                # on mark() running every tick)
                o.status = "cancelled"
                o.note = (o.note + " | " if o.note else "") + BAD_LIMIT_NOTE
                await self.db.upsert_order(o)
                log.warning("paper order %s (%s %s %g %s) dropped at startup: %s", o.id, o.account, o.side,
                            float(o.qty or 0), o.symbol, BAD_LIMIT_NOTE)
                continue
            self._book(o.account, getattr(o, "replay_id", None)).pending[o.id] = o
        self.zero_halted = (await self.db.get_kv(ZERO_HALT_KEY) or "") == ZERO_HALT_VALUE
        if self.zero_halted:
            self.zero_halt_detail = ZERO_HALT_MSG
        self._connected = True
        _register_end_hook()
        for book in self._books.values():
            log.info("paper account '%s'%s ready: cash=%.2f positions=%d pending=%d", book.account,
                     f" [replay {book.replay_id}]" if book.replay_id else "", book.cash,
                     sum(1 for p in book.positions.values() if p.qty), len(book.pending))

    async def reset(self, account: Optional[str] = None) -> None:
        """Forget in-memory state for ``account`` (every book of it; every account when None).

        The caller is responsible for wiping the tables (:meth:`Database.clear_trading`).
        """
        if account is None:
            self._fresh_books()
            return
        key = normalise_account(account)
        for k in [k for k in self._books if k[0] == key]:
            self._books.pop(k, None)
        self._books[(key, None)] = _Book(account=key, cash=self.starting_cash)

    # ------------------------------------------------------------------ Broker API
    async def submit(self, order: Order) -> Order:
        """Accept ``order`` into its account's *active* book after the founders' rules pass; market orders fill now.

        Raises :class:`OrderRejected` (never a silent rest) when R1-R4 refuse it: futures, non-tradable
        symbol, short sale, not enough cash, over the ceiling, no mark for a market order, the zero halt, or an
        order stamped with a replay that is not the running one (finding 10).
        """
        if order.qty <= 0:
            raise OrderRejected("quantity must be positive")
        if order.type == "limit" and order.limit_price is None:
            raise OrderRejected("limit order needs limit_price")
        if await self.is_zero_halted():
            raise OrderRejected(self.zero_halt_detail or ZERO_HALT_MSG)
        replay_id = active_replay_id()
        stamped = getattr(order, "replay_id", None)
        if stamped and stamped != replay_id:
            raise OrderRejected(f"order belongs to replay {stamped}, which is not running "
                                f"({'replay ' + replay_id if replay_id else 'no replay'} owns the clock)")
        order.account = normalise_account(order.account)
        book = self._book(order.account, replay_id)
        marks = self._marks_for(replay_id)
        sym = str(order.symbol).upper()
        order.symbol = sym
        if is_future(sym):
            raise OrderRejected(FUTURES_REJECT_MSG)
        if not is_tradable(sym, self.tradable):
            raise OrderRejected(f"{sym} is not a tradable instrument (R2: cash oil funds only: {', '.join(self.tradable)})")
        if order.side == "sell" and float(order.qty) > book.held(sym) + 1e-9:
            # R2 needs no price: a sale above the holding is refused before the mark is even looked at
            raise OrderRejected(f"sell {float(order.qty):g} {sym} exceeds the {max(book.held(sym), 0):g} held "
                                f"(R2: long only, no short selling)")
        mark = marks.get(sym)
        if mark is None and replay_id:
            # a replay book has seen no bar of this symbol yet: the last stored close at or before the replay
            # clock (db reads are capped) is the price the trader has in front of them
            mark = await self._mark_from_db(sym, marks)
        if order.type == "market":
            if mark is None:
                raise OrderRejected(f"no price for {sym} yet; a market order needs a current mark (R1 cash check)")
            fill_price = self._slipped(order, mark)
        else:
            lim = limit_of(order)
            if lim is None:
                raise OrderRejected(f"limit order needs a positive finite limit_price, got {order.limit_price!r}")
            fill_price = lim
        ok, reason = self._rules(book, sym, order.side, float(order.qty), fill_price)
        if not ok:
            raise OrderRejected(reason)
        if not order.id:
            order.id = new_order_id()
        order.broker = self.name
        order.status = "submitted"
        if replay_id and stamped is None:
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

    async def _mark_from_db(self, symbol: str, marks: dict[str, float]) -> Optional[float]:
        """Seed a partition's mark from the last stored price at or before the clock (capped read)."""
        try:
            pp = await self.db.latest_price(symbol)
        except Exception as e:  # noqa: BLE001
            log.debug("stored price for %s unavailable: %s", symbol, e)
            return None
        if pp is None or pp.close is None or float(pp.close) <= 0:
            return None
        marks[symbol] = float(pp.close)
        return marks[symbol]

    def _rules(self, book: _Book, symbol: str, side: str, qty: float, fill_price: float) -> tuple[bool, str]:
        """R1-R3 for one prospective fill in ``book`` (valued at its own partition's marks)."""
        marks = self._marks_for(book.replay_id)
        return check_rules(symbol, side, qty, fill_price, cash=book.cash, held_qty=book.held(symbol),
                           gross_other=book.gross(marks, exclude=symbol), equity=book.equity(marks),
                           max_gross_pct=self.max_gross_pct, max_notional_pct=self.max_notional_pct,
                           tradable=self.tradable)

    async def cancel(self, order_id: str, note: str = "") -> None:
        for book in list(self._books.values()):
            order = book.pending.pop(order_id, None)
            if order is not None:
                order.status = "cancelled"
                if note:
                    order.note = (order.note + " | " if order.note else "") + note
                await self.db.upsert_order(order)
                await bus.publish("order", order)
                return

    async def cancel_replay_orders(self, replay_id: Optional[str], note: str = REPLAY_ENDED_NOTE, *,
                                   sweep_ledger: bool = True) -> int:
        """Finding 10: cancel every order of ``replay_id`` still resting (in memory and, with ``sweep_ledger``, in
        the ``orders`` table) with ``note`` (default ``replay ended``). Returns how many orders were cancelled.
        Idempotent."""
        if not replay_id:
            return 0
        n = 0
        for book in list(self._books.values()):
            if book.replay_id != replay_id:
                continue
            for oid in list(book.pending):
                await self.cancel(oid, note)
                n += 1
        sweep = getattr(self.db, "cancel_replay_orders", None)
        if sweep_ledger and sweep is not None:
            try:
                n += int(await sweep(replay_id, note))
            except Exception as e:  # noqa: BLE001
                log.debug("replay order sweep failed: %s", e)
        if n:
            log.info("replay %s: %d resting order(s) cancelled (%s)", replay_id, n, note)
        return n

    async def order_status(self, order_id: str) -> Optional[Order]:
        """Current state of an order: the resting copy if it is still pending in any book, else the stored row."""
        for book in self._books.values():
            pending = book.pending.get(order_id)
            if pending is not None:
                return pending
        for o in await self.db.orders(limit=10_000, account=None, replay_id=ANY_REPLAY):
            if o.id == order_id:
                return o
        return None

    async def positions(self, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> list[TradingPosition]:
        book = self._book(account, replay_id)
        marks = self._marks_for(book.replay_id)
        return [p.snapshot(marks.get(s)) for s, p in sorted(book.positions.items()) if p.qty != 0]

    async def cash(self, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> float:
        return round(self._book(account, replay_id).cash, 2)

    async def equity(self, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> float:
        """Cash plus the market value of every open position of ``account``'s active (or given) book."""
        book = self._book(account, replay_id)
        return round(book.equity(self._marks_for(book.replay_id)), 2)

    async def gross_exposure(self, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> float:
        """Sum of |qty| x mark x multiplier over the open positions of ``account`` (R3 numerator)."""
        book = self._book(account, replay_id)
        return round(book.gross(self._marks_for(book.replay_id)), 2)

    async def exposure(self, symbol: str, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> float:
        """Signed quantity currently held in ``symbol`` (shares) by ``account``."""
        p = self._book(account, replay_id).positions.get(symbol)
        return p.qty if p else 0.0

    async def mark(self, symbol: str, price: float, ts: Optional[datetime] = None) -> None:
        """Update the active partition's mark, fill crossing orders of that partition, run the zero-halt check
        and (throttled) snapshot equity.

        ``ts`` is the timestamp of the bar the mark comes from (the bot passes ``PricePoint.ts``). A market
        order resting from a replay fills only at a bar **strictly after** the decision (``order.ts < ts``) and
        the fill records that bar in ``Fill.bar_ts``; without ``ts`` the mark counts as the next bar.
        Only orders whose ``replay_id`` is the current one are filled (finding 10): a practice order waits out a
        replay untouched, and an order of a replay that has ended is cancelled (``replay ended``).
        A mark for a full-size contract also marks the micro priced off it (``MARK_PROXY``: ``CL=F`` -> ``MCL=F``)
        so legacy rows stay valued; nothing can trade them any more (R1).
        """
        if price is None or price <= 0:
            return
        for micro, base in MARK_PROXY.items():
            if base == symbol and micro != symbol:
                await self.mark(micro, price, ts)
        rid = active_replay_id()
        self._marks_for(rid)[symbol] = float(price)
        bar_ts = _utc(ts) if ts is not None else None
        for book in list(self._books.values()):
            for oid, order in list(book.pending.items()):
                if order.symbol != symbol:
                    continue
                order_rid = getattr(order, "replay_id", None) or book.replay_id
                if order_rid != rid:
                    if order_rid is not None:
                        # left over from a replay that is not running any more: never fill it at today's price
                        await self.cancel(oid, REPLAY_ENDED_NOTE)
                    continue            # a practice order waits out the replay
                if order.type == "market":
                    if bar_ts is not None and _utc(order.ts) >= bar_ts:
                        continue        # this bar was already visible when the order was decided
                    book.pending.pop(oid, None)
                    await self._fill(book, order, self._slipped(order, price), bar_ts=bar_ts)
                    continue
                lim = limit_of(order)
                if lim is None:
                    # never abort the whole mark loop (R3 trim, R4 zero-halt, equity snapshots) over one bad order
                    await self.cancel(oid, BAD_LIMIT_NOTE)
                    continue
                if self._crosses(order, price):
                    book.pending.pop(oid, None)
                    await self._fill(book, order, lim, bar_ts=bar_ts)
            if book.replay_id == rid:
                # a replay book's snapshot is stamped with the replayed bar (== the clock, never ms past a hold);
                # a practice book keeps the clock: backfilled history is published with stamps far in the past
                await self._record_equity(book, ts=bar_ts if rid is not None else None)
        await self._check_zero(rid)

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

    async def _check_zero(self, replay_id: Optional[str] = None) -> None:
        """R4 over the books of one partition: equity <= 0 or cash < 0 -> practice: kv flag + ``halt``;
        replay: stop the replay (never the practice accounts)."""
        if replay_id is None and self.zero_halted:
            return
        if replay_id is not None and replay_id in self._replays_halted:
            return
        marks = self._marks_for(replay_id)
        for book in self._books_in(replay_id):
            eq = book.equity(marks)
            has_position = any(p.qty != 0 for p in book.positions.values())
            if book.cash < -1e-6 or (eq <= 0 and (has_position or book.fills > 0)):
                detail = f"account '{book.account}' equity {eq:,.2f}, cash {book.cash:,.2f}"
                if replay_id is None:
                    await self.trigger_zero_halt(detail)
                else:
                    await self.halt_replay(replay_id, detail)
                return

    async def trigger_zero_halt(self, detail: str) -> None:
        """Enter the zero halt (R4 "close everything, halt all trading"): kv flag, every resting order cancelled,
        every long position of every practice book sold at the mark, ``halt`` published, orders refused."""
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
        closed = await self._flatten_practice_books()
        await bus.publish("halt", {"reason": ZERO_HALT_VALUE, "detail": detail, "ts": utcnow().isoformat(),
                                   "accounts": sorted({b.account for b in self._books.values()}), "closed": closed})
        await bus.publish("log", {"ts": datetime.now(timezone.utc).isoformat(), "level": "error", "source": "paper",
                                  "text": f"ZERO HALT (R4): {detail}; {len(closed)} position(s) closed; "
                                          f"all trading stopped until reset_halt"})

    async def _flatten_practice_books(self) -> list[dict[str, Any]]:
        """R4 "close everything": sell every long position of every *practice* book at its current mark (one
        tick of slippage, normal commission) and record each sale as a filled ``halt-…`` market order so the
        ledger shows why the position disappeared. Returns one ``{account, symbol, qty, price}`` per sale.
        A short left by a legacy row cannot be bought back (R1/R2 refuse it) and a symbol without a mark cannot
        be priced: both are logged and left for the founders; the halt itself holds regardless."""
        marks = self._marks_for(None)
        closed: list[dict[str, Any]] = []
        for book in list(self._books_in(None)):
            for sym, pos in list(book.positions.items()):
                qty = float(pos.qty)
                if qty <= 0:
                    if qty < 0:
                        log.error("ZERO HALT (R4): account '%s' is short %g %s; cannot be bought back (R1/R2), left open",
                                  book.account, -qty, sym)
                    continue
                mark = marks.get(sym)
                if mark is None:
                    mark = await self._mark_from_db(sym, marks)
                if mark is None or mark <= 0:
                    log.error("ZERO HALT (R4): no mark for %s; %g held by '%s' left open", sym, qty, book.account)
                    continue
                order = Order(id=new_order_id("halt"), ts=utcnow(), symbol=sym, side="sell", qty=qty, type="market",
                              status="submitted", broker=self.name, account=book.account,
                              note="zero halt (R4): flatten, position closed")
                price = self._slipped(order, mark)
                try:
                    await self.db.upsert_order(order)
                    await self._fill(book, order, price)
                except Exception as e:  # noqa: BLE001
                    log.error("ZERO HALT (R4): could not close %g %s of '%s': %s", qty, sym, book.account, e)
                    continue
                if order.status == "filled":
                    closed.append({"account": book.account, "symbol": sym, "qty": qty, "price": price})
                    log.error("ZERO HALT (R4): closed %g %s of '%s' at %.4f", qty, sym, book.account, price)
        return closed

    async def halt_replay(self, replay_id: str, detail: str) -> None:
        """R4 inside a replay book: cancel that replay's resting orders, publish ``halt`` with the ``replay_id``
        and stop the replay session with reason ``zero`` (``session.halt('zero')`` when the engine offers it,
        else ``session.stop('zero')``). The practice accounts and kv ``trading:halted`` are not touched."""
        if replay_id in self._replays_halted:
            return
        self._replays_halted.add(replay_id)
        log.error("ZERO HALT (R4) in replay %s: %s; stopping the replay", replay_id, detail)
        await self.cancel_replay_orders(replay_id, "zero halt (R4): replay stopped")
        await bus.publish("halt", {"reason": ZERO_HALT_VALUE, "detail": detail, "ts": utcnow().isoformat(),
                                   "replay_id": replay_id, "scope": "replay"})
        await bus.publish("log", {"ts": datetime.now(timezone.utc).isoformat(), "level": "error", "source": "paper",
                                  "text": f"ZERO HALT (R4) in replay {replay_id}: {detail}; replay stopped"})
        try:
            from ..replay import active
            session = active()
        except Exception:  # noqa: BLE001
            session = None
        if session is None or getattr(session, "id", None) != replay_id:
            return
        stopper = getattr(session, "halt", None) or getattr(session, "stop", None)
        if stopper is None:
            return
        # the mark that tripped this usually arrives from inside the replay's own driver task; stopping it
        # from there would cancel the task we are running in, so the stop is scheduled instead.
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._stop_session(stopper, replay_id))

    @staticmethod
    async def _stop_session(stopper: Any, replay_id: str) -> None:
        try:
            await stopper("zero")
        except Exception as e:  # noqa: BLE001
            log.warning("could not stop replay %s after the zero halt: %s", replay_id, e)

    async def clear_zero_halt(self) -> None:
        """Founder action (``POST /api/trading/reset_halt`` with ``{"confirm": "RESET"}``): clear the flag; books
        are left as the halt left them (positions already closed, cash as it stands)."""
        self.zero_halted = False
        self.zero_halt_detail = ""
        await self.db.set_kv(ZERO_HALT_KEY, "")
        log.warning("zero halt cleared by operator")

    # ------------------------------------------------------------------ accounts
    def account_names(self, replay_id: Optional[str] = ACTIVE_REPLAY) -> list[str]:
        """Known accounts: the configured ones first, then any opened on first use in the active partition."""
        rid = _resolve(replay_id)
        names = list(self._configured)
        for (acct, r) in self._books:
            if r == rid and acct not in names:
                names.append(acct)
        return names

    async def day_pnl(self, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> float:
        """Equity now minus the last equity recorded before today's (simulated/replay) UTC midnight in the
        same book; a book with no history before today started the day at ``starting_cash``."""
        book = self._book(account, replay_id)
        now = utcnow()
        day_start = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)
        ref = await self.db.equity_before(day_start, account=book.account, replay_id=book.replay_id)
        if ref is None:
            ref = self.starting_cash
        return round(await self.equity(book.account, book.replay_id) - ref, 2)

    async def portfolio(self, account: str = DEFAULT_ACCOUNT, replay_id: Optional[str] = ACTIVE_REPLAY) -> Portfolio:
        """Portfolio snapshot of one account's active book (the bot fills in ``bot_running``/``halted`` for its own)."""
        return await self.portfolio_for(account, replay_id)

    async def portfolio_for(self, account: str, replay_id: Optional[str] = ACTIVE_REPLAY) -> Portfolio:
        """Portfolio of the ``(account, replay_id)`` book: ``None`` = the practice book, a replay id = that
        replay's book (fresh at ``starting_cash`` when it never traded). For the replay engine's scoring."""
        book = self._book(account, replay_id)
        positions = await self.positions(book.account, book.replay_id)
        equity = await self.equity(book.account, book.replay_id)
        dd = await max_drawdown_for(self.db, book.account, book.replay_id, equity) if getattr(self, "db", None) is not None else 0.0
        return Portfolio(ts=utcnow(), cash=await self.cash(book.account, book.replay_id),
                         equity=equity, positions=positions, max_drawdown=dd,
                         daily_pnl=await self.day_pnl(book.account, book.replay_id), broker=self.name, account=book.account,
                         halted=self.zero_halted, halt_reason=self.zero_halt_detail if self.zero_halted else "")

    async def accounts(self, replay_id: Optional[str] = ACTIVE_REPLAY) -> list[dict[str, Any]]:
        """``[{account, replay_id, equity, cash, day_pnl, positions_count, gross_exposure, gross_pct, over_cap,
        zero_halted}]`` for every account's book in the active partition (the running replay's books while a
        replay is active, the practice books otherwise). ``over_cap`` is the R3 warning for manual desks."""
        out = []
        cap = self.max_gross_pct
        rid = _resolve(replay_id)
        for key in self.account_names(rid):
            book = self._book(key, rid)
            equity = await self.equity(key, rid)
            gross = await self.gross_exposure(key, rid)
            pct = round(gross / equity, 4) if equity > 0 else (0.0 if gross == 0 else 1.0)
            out.append({"account": key, "replay_id": rid, "equity": equity, "cash": await self.cash(key, rid),
                        "day_pnl": await self.day_pnl(key, rid),
                        "positions_count": sum(1 for p in book.positions.values() if p.qty != 0),
                        "gross_exposure": gross, "gross_pct": pct, "over_cap": gross > cap * max(equity, 0.0) + 1e-6,
                        "zero_halted": self.zero_halted})
        return out

    # ------------------------------------------------------------------ extras used by the bot/UI
    @property
    def marks(self) -> dict[str, float]:
        """Marks of the active partition (replayed prices during a replay, today's otherwise)."""
        return dict(self._marks_for(ACTIVE_REPLAY))

    def marks_for(self, replay_id: Optional[str]) -> dict[str, float]:
        return dict(self._marks_for(replay_id))

    @property
    def pending_orders(self) -> list[Order]:
        """Resting orders of the active partition."""
        rid = active_replay_id()
        return [o for b in self._books.values() if b.replay_id == rid for o in b.pending.values()]

    @property
    def commissions_paid(self) -> float:
        rid = active_replay_id()
        return round(sum(b.commissions_paid for b in self._books.values() if b.replay_id == rid), 2)

    @property
    def realized_pnl(self) -> float:
        rid = active_replay_id()
        return round(sum(p.realized_pnl for b in self._books.values() if b.replay_id == rid
                         for p in b.positions.values()), 2)

    async def record_equity(self, force: bool = False, account: Optional[str] = None) -> None:
        """Write an equity snapshot for ``account`` (all active-partition books when None), honouring the
        throttle unless ``force``."""
        rid = active_replay_id()
        books = [self._book(account, rid)] if account is not None else self._books_in(rid)
        for book in books:
            await self._record_equity(book, force=force)

    # ------------------------------------------------------------------ internals
    @staticmethod
    def _crosses(order: Order, mark: float) -> bool:
        lim = limit_of(order)
        if lim is None:
            return False                # a limit order without a usable limit never fills (see BAD_LIMIT_NOTE)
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
        rid = getattr(order, "replay_id", None) or book.replay_id
        if rid and "replay_id" in getattr(Fill, "model_fields", {}):
            extra["replay_id"] = rid
        # A replay fill is stamped with the bar it was taken at: the hold sits exactly at the bar's 23:59:59 while
        # the offset clock drifts a few ms past it between ticks (finding 8). Never before the order itself; a
        # practice fill keeps the clock (a live bar's stamp is its start, minutes before it arrives).
        fill_ts = bar_ts if (bar_ts is not None and book.replay_id is not None and bar_ts > _utc(order.ts)) else utcnow()
        fill = Fill(order_id=order.id, ts=fill_ts, symbol=order.symbol, side=order.side, qty=order.qty,
                    price=price, commission=fee, account=book.account, **extra)
        self._apply_fill(book, fill)
        order.status = "filled"
        await self.db.add_fill(fill)
        await self.db.upsert_order(order)
        await bus.publish("fill", fill)
        await bus.publish("order", order)
        log.info("paper fill [%s%s] %s %g %s @ %.4f (comm %.2f) cash now %.2f", book.account,
                 f"/{book.replay_id}" if book.replay_id else "", order.side, order.qty, order.symbol, price,
                 fill.commission, book.cash)
        await self._record_equity(book, force=True, ts=fill_ts)

    async def _record_equity(self, book: _Book, force: bool = False, ts: Optional[datetime] = None) -> None:
        """Equity snapshot of ``book`` stamped ``ts`` (the bar the mark came from) or the clock; throttled unless ``force``."""
        now = _utc(ts) if ts is not None else utcnow()
        # A replay marks several symbols at one bar instant. The first (say BNO) snapshots the book with yesterday's
        # USO price, so later marks at the same instant must replace that row, not be throttled away.
        last = book.last_equity_ts
        if not force and last and now != last and now - last < self.EQUITY_THROTTLE:
            return
        book.last_equity_ts = now
        marks = self._marks_for(book.replay_id)
        await self.db.add_equity(now, round(book.equity(marks), 2), round(book.cash, 2), account=book.account,
                                 replay_id=book.replay_id)


# ---------------------------------------------------------------------- replay-end hook (finding 10)
async def on_replay_end(db: Any, replay_id: Optional[str], note: str = REPLAY_ENDED_NOTE, *,
                        sweep_ledger: bool = True) -> int:
    """Cancel every resting order of ``replay_id`` in every live PaperBroker and (``sweep_ledger``) in the
    ``orders`` table.

    The replay engine calls this (directly, or through ``replay.register_end_hook``) from stop/finish. Returns
    the number of orders cancelled. Safe to call twice. ``sweep_ledger=False`` leaves rows that only the ledger
    knows about to the caller (the engine's own ``_cancel_resting_orders`` sweep, which publishes each one).
    """
    if not replay_id:
        return 0
    n = 0
    for broker in list(_instances):
        try:
            n += await broker.cancel_replay_orders(replay_id, note, sweep_ledger=sweep_ledger)
        except Exception as e:  # noqa: BLE001
            log.warning("replay %s: cancelling resting orders failed: %s", replay_id, e)
    sweep = getattr(db, "cancel_replay_orders", None)
    if sweep_ledger and sweep is not None:
        try:
            n += int(await sweep(replay_id, note))
        except Exception as e:  # noqa: BLE001
            log.debug("replay %s: ledger sweep failed: %s", replay_id, e)
    return n


async def _end_hook(session: Any) -> None:
    """``replay.register_end_hook`` callback: ``session`` is the ReplaySession that just ended.

    Only the live brokers' books are cancelled here; the engine sweeps the ``orders`` table itself right after the
    hooks (and publishes every row it cancels), so the ledger is not swept twice.
    """
    await on_replay_end(getattr(session, "db", None), getattr(session, "id", None), sweep_ledger=False)


def _register_end_hook() -> None:
    """Register :func:`_end_hook` with the replay engine once (no-op when the engine lacks the hook)."""
    global _hook_registered
    if _hook_registered:
        return
    try:
        from .. import replay as replay_mod
    except Exception:  # noqa: BLE001
        return
    reg = getattr(replay_mod, "register_end_hook", None)
    if reg is None:
        return
    try:
        reg(_end_hook)
        _hook_registered = True
    except Exception as e:  # noqa: BLE001
        log.debug("replay end hook not registered: %s", e)


async def max_drawdown_for(db: Any, account: str, replay_id: Optional[str], current_equity: Optional[float] = None) -> float:
    """Fractional worst peak-to-trough fall of the ``(account, replay_id)`` book, from its stored equity rows plus
    ``current_equity`` (Donald's rehearsal finding 3: named accounts always showed 0.0). Same unit as the bot's
    ``risk.drawdown``: 0.0143 means 1.43%."""
    try:
        rows = await db.equity_curve(limit=100_000, account=account, replay_id=replay_id)
    except Exception:  # noqa: BLE001
        rows = []
    values = [float(r.get("equity") or 0.0) for r in rows if isinstance(r, dict)]
    if current_equity is not None:
        values.append(float(current_equity))
    peak, worst = None, 0.0
    for v in values:
        if peak is None or v > peak:
            peak = v
        elif peak > 0:
            worst = max(worst, (peak - v) / peak)
    return round(worst, 4)


async def portfolio_for(db: Any, account: str, replay_id: Optional[str], *, marks: Optional[dict[str, float]] = None,
                        starting_cash: Optional[float] = None, settings: Settings | None = None) -> Portfolio:
    """Portfolio of the ``(account, replay_id)`` book rebuilt from the stored fills alone (no broker instance
    needed: replay scoring after a restart). ``marks`` values the open positions (default: the last stored
    close at or before the clock, a capped read); ``starting_cash`` defaults to ``trading.starting_cash``."""
    s = settings or default_settings
    cash0 = starting_cash
    if cash0 is None:
        override = s.get("trading.paper_start_cash", None)
        cash0 = float(override) if override not in (None, "") else float(s.get("trading.starting_cash", 100_000.0))
    book = _Book(account=normalise_account(account), cash=float(cash0), replay_id=replay_id)
    for f in await db.fills(limit=1_000_000, account=book.account, replay_id=replay_id):
        PaperBroker._apply_fill(book, f)
    mk: dict[str, float] = dict(marks or {})
    for sym in book.positions:
        if sym not in mk:
            try:
                pp = await db.latest_price(sym)
            except Exception:  # noqa: BLE001
                pp = None
            if pp is not None and pp.close:
                mk[sym] = float(pp.close)
    positions = [p.snapshot(mk.get(sym)) for sym, p in sorted(book.positions.items()) if p.qty != 0]
    equity = round(book.equity(mk), 2)
    return Portfolio(ts=utcnow(), cash=round(book.cash, 2), equity=equity, positions=positions,
                     max_drawdown=await max_drawdown_for(db, book.account, replay_id, equity), broker="paper", account=book.account)


__all__ = ["PaperBroker", "DEFAULT_ACCOUNTS", "REPLAY_ENDED_NOTE", "normalise_account", "active_replay_id",
           "on_replay_end", "portfolio_for", "max_drawdown_for"]
