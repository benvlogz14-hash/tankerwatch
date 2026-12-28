"""Broker protocol, instrument constants and shared helpers for the trading package.

Every broker (paper, Alpaca, IBKR) implements :class:`Broker`.  The bot only ever talks to that
interface, so swapping brokers is a config change (``trading.broker``).

Conventions shared by all brokers
---------------------------------
* ``Order.qty`` is always expressed in the *instrument's own units*: contracts for futures
  (``CL=F``, ``BZ=F``), shares for ETFs (``USO``, ``BNO``).  Brokers that cannot trade futures
  (Alpaca) translate contracts into an ETF proxy internally and report ``exposure()`` back in
  contract-equivalents so the bot's position maths stays in one unit.
* P&L on a position is ``(price_change) * qty * CONTRACT_MULTIPLIER[symbol]``.
* Brokers never import network libraries at module import time; everything that touches the
  network lives inside ``async`` methods.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional, Protocol, runtime_checkable

from ..config import TRADABLE_ALLOWED
from ..models import Order, TradingPosition

log = logging.getLogger("tankerwatch.trading.broker")

#: Dollar value of a one-point move for one unit of the instrument.  ``MCL=F`` is NYMEX micro WTI
#: (100 bbl, one tenth of ``CL=F``; the live preset in the founders' risk agreement).
CONTRACT_MULTIPLIER: dict[str, float] = {"CL=F": 1000, "BZ=F": 1000, "MCL=F": 100, "USO": 1, "BNO": 1}

#: Minimum price increment.  Paper fills slip by exactly one tick against the trader.
TICK_SIZE: dict[str, float] = {"CL=F": 0.01, "BZ=F": 0.01, "MCL=F": 0.01, "USO": 0.01, "BNO": 0.01}

#: Round-trip-per-side commission in USD per unit.  Futures $2.50/contract ($0.85 micro), ETFs commission-free.
COMMISSION_PER_UNIT: dict[str, float] = {"CL=F": 2.50, "BZ=F": 2.50, "MCL=F": 0.85, "USO": 0.0, "BNO": 0.0}

#: Futures symbol -> commission-free ETF that tracks it (used by brokers without futures access).
ETF_PROXY: dict[str, str] = {"CL=F": "USO", "BZ=F": "BNO", "MCL=F": "USO"}
#: ETF -> the full-size contract it stands in for (the micro maps to the same ETF, so this is explicit).
PROXY_OF: dict[str, str] = {"USO": "CL=F", "BNO": "BZ=F"}

#: Symbols priced off another symbol's mark: the micro contract trades at the full-size price, and no
#: price feed (simulator, Yahoo) publishes it separately.  ``PaperBroker.mark('CL=F', px)`` also marks
#: ``MCL=F``; the bot treats a ``CL=F`` price as its own when its instrument is ``MCL=F``.
MARK_PROXY: dict[str, str] = {"MCL=F": "CL=F"}

#: Symbols treated as futures contracts (margin-settled, commission per contract).  Reference / signal /
#: backtest symbols only: the founders' rule R1 (never borrow) makes them untradable in every account.
FUTURES: frozenset[str] = frozenset({"CL=F", "BZ=F", "MCL=F"})

#: Cash oil funds the bot and every paper account may trade (R2: long-only, no margin).  ``trading.tradable``
#: may narrow this list but never widen it: not a futures contract, not a leveraged / inverse fund (UCO, SCO).
TRADABLE_DEFAULT: tuple[str, ...] = TRADABLE_ALLOWED

#: Exact rejection text for any futures order (API 422 detail and ``OrderRejected`` message).
FUTURES_REJECT_MSG = "futures are not tradable (R1: never borrow)"

#: Valid broker names accepted in ``trading.broker``.
BROKER_NAMES: tuple[str, ...] = ("paper", "alpaca", "ibkr")

#: Exact phrase a user must type into ``trading.live_ack`` before any non-paper order is allowed.
LIVE_ACK_PHRASE = "I UNDERSTAND"


class BrokerError(Exception):
    """Base class for broker failures (rejected order, transport error, ...)."""


class BrokerUnavailable(BrokerError):
    """The broker cannot be used right now (missing keys, not connected, host unreachable)."""


class NotInstalled(BrokerUnavailable):
    """An optional third-party client library (e.g. ``ib_insync``) is not installed."""


class OrderRejected(BrokerError):
    """The broker (or the risk manager) refused an order."""


def new_order_id(prefix: str = "tw") -> str:
    """Return a unique, sortable order id such as ``tw-20260101T120000-3fa9c2d1``."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"


def is_future(symbol: str) -> bool:
    """True for exchange-traded futures contracts (CL=F, BZ=F, MCL=F, anything Yahoo-style ``=F``)."""
    return symbol in FUTURES or str(symbol).upper().endswith("=F")


_tradable_warned: set[str] = set()


def normalise_tradable(values: Optional[Iterable[str]]) -> tuple[str, ...]:
    """Upper-cased tradable list from config clamped to ``TRADABLE_DEFAULT`` (USO/BNO): futures (R1) and any
    other symbol, leveraged or inverse oil funds included (UCO, SCO: leverage / shorting by proxy), are dropped
    (logged once per symbol), exactly as ``clamp_pct`` clamps the ceilings. Empty after clamping -> the default."""
    out: list[str] = []
    for v in values or ():
        sym = str(v).strip().upper()
        if not sym or sym in out:
            continue
        if sym not in TRADABLE_DEFAULT:
            if sym not in _tradable_warned:
                _tradable_warned.add(sym)
                log.warning("trading.tradable names %s; only %s may be traded (R1/R2: cash oil funds, long-only, "
                            "no leverage), ignored", sym, "/".join(TRADABLE_DEFAULT))
            continue
        out.append(sym)
    return tuple(out) or TRADABLE_DEFAULT


def is_tradable(symbol: str, tradable: Optional[Iterable[str]] = None) -> bool:
    """True when ``symbol`` is a cash oil fund the founders allow (never a future)."""
    sym = str(symbol).strip().upper()
    return not is_future(sym) and sym in normalise_tradable(tradable)


def price_symbol(symbol: str) -> str:
    """The symbol whose price feed marks ``symbol`` (``CL=F`` for ``MCL=F``; itself otherwise)."""
    return MARK_PROXY.get(symbol, symbol)


def multiplier(symbol: str) -> float:
    """Contract multiplier for ``symbol`` (1.0 when unknown)."""
    return float(CONTRACT_MULTIPLIER.get(symbol, 1.0))


def tick_size(symbol: str) -> float:
    """Minimum price increment for ``symbol`` (0.01 when unknown)."""
    return float(TICK_SIZE.get(symbol, 0.01))


def commission_for(symbol: str, qty: float) -> float:
    """Commission charged for trading ``qty`` units of ``symbol`` (one side)."""
    return round(abs(qty) * COMMISSION_PER_UNIT.get(symbol, 0.0), 2)


def round_to_tick(symbol: str, price: float) -> float:
    """Snap ``price`` to the instrument's tick grid (avoids 70.0100000001 artefacts)."""
    tick = tick_size(symbol)
    return round(round(price / tick) * tick, 6)


def notional(symbol: str, qty: float, price: float) -> float:
    """Dollar notional of ``qty`` units at ``price`` (absolute value)."""
    return abs(qty) * price * multiplier(symbol)


def side_sign(side: str) -> int:
    """+1 for buy, -1 for sell."""
    return 1 if side == "buy" else -1


@runtime_checkable
class Broker(Protocol):
    """Interface every execution venue must implement.

    Implementations must be safe to construct without network or API keys; all I/O happens in the
    async methods.  ``connect()`` should raise :class:`BrokerUnavailable` with a human-readable
    message when the venue cannot be used (missing keys, library not installed, host down).
    """

    name: str

    async def connect(self) -> None:
        """Establish the session (or replay persisted state for the paper broker)."""

    async def submit(self, order: Order) -> Order:
        """Send ``order`` to the venue and return it with updated ``status``/``broker``."""

    async def cancel(self, order_id: str) -> None:
        """Cancel a working order; no-op if it is already done."""

    async def positions(self) -> list[TradingPosition]:
        """Open positions with marked prices and P&L."""

    async def cash(self) -> float:
        """Settled cash balance in USD."""

    async def mark(self, symbol: str, price: float) -> None:
        """Feed the latest market price for ``symbol`` (drives paper fills and P&L marks)."""

    async def order_status(self, order_id: str) -> Optional[Order]:
        """Current venue state of a previously submitted order (None if unknown). Lets the bot track
        accepted-but-unfilled orders so a re-evaluated signal never doubles a working position."""


__all__ = [
    "Broker", "BrokerError", "BrokerUnavailable", "NotInstalled", "OrderRejected",
    "CONTRACT_MULTIPLIER", "TICK_SIZE", "COMMISSION_PER_UNIT", "ETF_PROXY", "PROXY_OF", "MARK_PROXY", "FUTURES",
    "BROKER_NAMES", "LIVE_ACK_PHRASE", "TRADABLE_DEFAULT", "FUTURES_REJECT_MSG", "new_order_id", "is_future",
    "is_tradable", "normalise_tradable", "price_symbol", "multiplier", "tick_size", "commission_for", "round_to_tick",
    "notional", "side_sign",
]
