"""Risk manager: the founders' trading rules (SPEC Addendum 3, R1-R4, R7) plus the drawdown kill switch.

The rules bind **every** account (the bot's, the founders' practice desks, any live account):

``R1 never borrow``      a fill may never make cash negative; futures (``CL=F``, ``BZ=F``, ``MCL=F``, anything
                         ``=F``) are reference symbols only and are refused outright.
``R2 long-only funds``   only the cash oil funds in ``trading.tradable`` (default USO, BNO) may be traded, and a
                         sell may never exceed the held quantity (no shorts).
``R3 100 % ceiling``     gross exposure (shares x mark) <= ``trading.max_gross_pct`` x equity after the fill, with
                         the config value hard-clamped to <= 1.0; ``trading.max_notional_pct`` caps one instrument
                         the same way.  When marks push the bot's book above the ceiling the bot trims (``bot.py``).
``R4 zero halt``         kv ``trading:halted = 'zero'`` (set by the paper broker / the bot when any equity <= 0 or
                         cash < 0) refuses every new order until ``POST /api/trading/reset_halt``.
``R7 real money off``    a non-paper order needs ``trading.live_enabled``, ``trading.live_ack == 'I UNDERSTAND'``
                         **and** a practice verdict of ``eligible``; the refusal names the missing condition.

:func:`check_rules` is the pure, account-agnostic core shared by :class:`RiskManager` (the bot's gate) and
:class:`~tankerwatch.trading.paper.PaperBroker` (every paper book).  The drawdown kill switch and daily-loss
limit stay bot-only state on :class:`RiskManager`.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timezone
from typing import Any, Iterable, Mapping, Optional

from ..config import Settings, settings as default_settings
from ..models import Order, Portfolio
from .broker import (FUTURES_REJECT_MSG, LIVE_ACK_PHRASE, commission_for, is_future, is_tradable, multiplier,
                     normalise_tradable, notional, tick_size)

log = logging.getLogger("tankerwatch.trading.risk")

#: kv key holding the zero-halt flag (value ``'zero'`` while halted; empty / missing otherwise).
ZERO_HALT_KEY = "trading:halted"
ZERO_HALT_VALUE = "zero"
ZERO_HALT_MSG = ("trading halted: an account hit zero equity (R4: the account never goes negative); "
                 "POST /api/trading/reset_halt to resume")

#: Practice verdict required before a single real-money order (R6/R7).
LIVE_VERDICT_REQUIRED = "eligible"

_clamp_warned: set[str] = set()


def clamp_pct(value: Any, key: str = "trading.max_gross_pct", default: float = 1.0) -> float:
    """Fraction in ``(0, 1]``: anything above 1.0 behaves as 1.0 (logged once per key), junk becomes ``default``."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = default
    if not math.isfinite(v) or v <= 0:
        v = default
    if v > 1.0:
        if key not in _clamp_warned:
            _clamp_warned.add(key)
            log.warning("%s=%s exceeds 1.0; the founders' ceiling is 100%% of equity (R3), clamped to 1.0", key, value)
        v = 1.0
    return v


def gross_exposure(positions: Iterable[Any], marks: Optional[Mapping[str, float]] = None) -> float:
    """Sum of |qty| x mark x multiplier over ``positions`` (objects with ``symbol``/``qty``/``market_price``)."""
    total = 0.0
    for p in positions:
        qty = float(getattr(p, "qty", 0.0) or 0.0)
        if qty == 0:
            continue
        mark = None
        if marks is not None:
            mark = marks.get(p.symbol)
        if mark is None:
            mark = getattr(p, "market_price", None) or getattr(p, "avg_price", 0.0) or 0.0
        total += abs(qty) * float(mark) * multiplier(p.symbol)
    return total


def check_rules(symbol: str, side: str, qty: float, fill_price: float, *, cash: float, held_qty: float,
                gross_other: float, equity: float, max_gross_pct: float = 1.0, max_notional_pct: float = 1.0,
                tradable: Optional[Iterable[str]] = None, commission: Optional[float] = None) -> tuple[bool, str]:
    """Apply R1-R3 to one prospective fill. Returns ``(ok, reason)``.

    Args:
        symbol, side, qty: the order.
        fill_price: the price the fill would happen at (paper: the slipped mark; use mark + tick when unknown).
        cash: settled cash of the account before the fill.
        held_qty: signed quantity already held in ``symbol``.
        gross_other: gross exposure of every *other* position in the account (shares x mark x multiplier).
        equity: account equity before the fill (cash + market value).
        max_gross_pct / max_notional_pct: ceilings as fractions of equity; both are clamped to <= 1.0 here.
        tradable: allowed instruments (``trading.tradable``); futures are never allowed whatever it says.
        commission: override of :func:`commission_for` (defaults to the instrument table).
    """
    sym = str(symbol).strip().upper()
    if qty is None or not math.isfinite(qty) or qty <= 0:
        return False, "quantity must be a positive finite number"
    if fill_price is None or not math.isfinite(fill_price) or fill_price <= 0:
        return False, f"no valid price for {sym}"
    if is_future(sym):
        return False, FUTURES_REJECT_MSG
    if not is_tradable(sym, tradable):
        allowed = ", ".join(normalise_tradable(tradable))
        return False, f"{sym} is not a tradable instrument (R2: cash oil funds only: {allowed})"
    mult = multiplier(sym)
    fee = commission_for(sym, qty) if commission is None else float(commission)
    if side == "sell":
        if qty > held_qty + 1e-9:
            return False, (f"sell {qty:g} {sym} exceeds the {max(held_qty, 0):g} held (R2: long only, no short selling)")
        return True, "ok (reducing position)"
    # ---- buy ----
    cost = qty * fill_price * mult + fee
    if cost > cash + 1e-6:
        return False, (f"buying {qty:g} {sym} costs ${cost:,.2f} but cash is ${cash:,.2f} (R1: never borrow)")
    gross_cap = clamp_pct(max_gross_pct, "trading.max_gross_pct")
    inst_cap = clamp_pct(max_notional_pct, "trading.max_notional_pct")
    new_qty = held_qty + qty
    inst_notional = notional(sym, new_qty, fill_price)
    gross_after = gross_other + inst_notional
    eq = max(float(equity), 0.0)
    if gross_after > gross_cap * eq + 1e-6:
        return False, (f"gross exposure after fill ${gross_after:,.0f} exceeds {gross_cap:.0%} of equity "
                       f"(${gross_cap * eq:,.0f}) (R3: whole-account ceiling)")
    if inst_notional > inst_cap * eq + 1e-6:
        return False, (f"notional cap: resulting {sym} position {new_qty:g} x {fill_price:.2f} = ${inst_notional:,.0f} "
                       f"exceeds {inst_cap:.0%} of equity (${inst_cap * eq:,.0f}) (R3)")
    return True, "ok"


class RiskManager:
    """Stateful gatekeeper consulted before every bot order and on every portfolio observation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or default_settings
        self.halted = False
        self.halt_reason = ""
        self.peak_equity: Optional[float] = None
        self.start_of_day_equity: Optional[float] = None
        self.day: Optional[date] = None
        self.last_equity: Optional[float] = None
        #: Latest practice verdict (R6) the bot fed in; only ``'eligible'`` unlocks a live order (R7).
        self.practice_verdict: str = "unknown"

    # ------------------------------------------------------------------ settings accessors
    @property
    def max_notional_pct(self) -> float:
        """Per-instrument ceiling as a fraction of equity (default 1.0, never above 1.0)."""
        return clamp_pct(self.settings.get("trading.max_notional_pct", 1.0), "trading.max_notional_pct")

    @property
    def max_gross_pct(self) -> float:
        """Whole-account ceiling as a fraction of equity (default 1.0, hard-clamped to 1.0 — R3)."""
        return clamp_pct(self.settings.get("trading.max_gross_pct", 1.0), "trading.max_gross_pct")

    @property
    def tradable(self) -> tuple[str, ...]:
        """Instruments the founders allow (``trading.tradable``; futures stripped)."""
        return normalise_tradable(self.settings.get("trading.tradable") or None)

    @property
    def daily_loss_limit_pct(self) -> float:
        return float(self.settings.get("trading.daily_loss_limit_pct", 0.02))

    @property
    def max_drawdown_pct(self) -> float:
        return float(self.settings.get("trading.max_drawdown_pct", 0.10))

    def live_enabled(self) -> bool:
        enabled = self.settings.get("trading.live_enabled", False)
        return enabled if isinstance(enabled, bool) else str(enabled).strip().lower() in ("1", "true", "yes")

    def live_ack_ok(self) -> bool:
        return str(self.settings.get("trading.live_ack", "") or "").strip() == LIVE_ACK_PHRASE

    def live_allowed(self) -> bool:
        """True only when the flag, the typed acknowledgement *and* the practice verdict allow real money (R7)."""
        return self.live_gate()[0]

    def live_gate(self) -> tuple[bool, str]:
        """``(ok, reason)`` for a real-money order; the reason names the exact missing condition (R7)."""
        if not self.live_enabled():
            return False, "live-trading lock (R7): trading.live_enabled is false"
        if not self.live_ack_ok():
            return False, f"live-trading lock (R7): trading.live_ack is not '{LIVE_ACK_PHRASE}'"
        if self.practice_verdict != LIVE_VERDICT_REQUIRED:
            return False, (f"live-trading lock (R7): practice verdict is '{self.practice_verdict}', "
                           f"'{LIVE_VERDICT_REQUIRED}' required (>= 90 real-data days and the bot at or above "
                           f"buy-and-hold USO; see GET /api/trading/practice)")
        return True, "live trading armed"

    # ------------------------------------------------------------------ observation
    def observe(self, equity: float, ts: Optional[datetime] = None) -> bool:
        """Feed the latest equity; rolls the daily baseline, tracks the peak and trips the kill switch.

        Returns True when persistent state changed (new day, new peak, halt), so callers can persist it.
        Non-positive / non-finite equity is a broken broker read (or the R4 zero halt, handled by the bot),
        not a drawdown: it is ignored here.
        """
        try:
            equity = float(equity)
        except (TypeError, ValueError):
            return False
        if not (equity > 0.0) or equity != equity or equity in (float("inf"), float("-inf")):
            return False
        ts = ts or datetime.now(timezone.utc)
        today = ts.astimezone(timezone.utc).date()
        changed = False
        if self.day != today or self.start_of_day_equity is None:
            self.day = today
            self.start_of_day_equity = equity
            changed = True
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
            changed = True
        self.last_equity = equity
        dd = self.drawdown(equity)
        if not self.halted and dd >= self.max_drawdown_pct > 0:
            self.halted = True
            self.halt_reason = (f"max drawdown kill switch: equity {equity:,.0f} is {dd:.1%} below peak "
                                f"{self.peak_equity:,.0f} (limit {self.max_drawdown_pct:.0%}); manual reset required")
            changed = True
        return changed

    def drawdown(self, equity: Optional[float] = None) -> float:
        """Fractional drawdown from the equity peak (0 when no peak yet)."""
        eq = self.last_equity if equity is None else equity
        if not self.peak_equity or eq is None or self.peak_equity <= 0:
            return 0.0
        return max(0.0, (self.peak_equity - eq) / self.peak_equity)

    def daily_pnl(self, equity: Optional[float] = None) -> float:
        eq = self.last_equity if equity is None else equity
        if eq is None or self.start_of_day_equity is None:
            return 0.0
        return eq - self.start_of_day_equity

    def daily_loss_hit(self, equity: float) -> bool:
        sod = self.start_of_day_equity
        if not sod or sod <= 0:
            return False
        return (equity - sod) / sod <= -self.daily_loss_limit_pct

    def reset(self, equity: Optional[float] = None) -> None:
        """Clear the kill switch; the peak restarts from ``equity`` (or the last seen value)."""
        self.halted = False
        self.halt_reason = ""
        base = equity if equity is not None else self.last_equity
        self.peak_equity = base
        if equity is not None:
            self.start_of_day_equity = equity
            self.last_equity = equity

    # ------------------------------------------------------------------ gate
    def check(self, order: Order, portfolio: Portfolio, price: float) -> tuple[bool, str]:
        """Return ``(ok, reason)`` for ``order`` given the current ``portfolio`` and ``price`` (the mark).

        Order of checks: sanity, live lock (R7), broker readable, futures / tradable list (R1/R2),
        short-sell guard (R2), reducing orders pass, kill switch, daily-loss limit, cash (R1) and ceilings (R3).
        """
        if order.qty <= 0:
            return False, "quantity must be positive"
        if price is None or price <= 0:
            return False, f"no valid price for {order.symbol}"
        broker = (order.broker or portfolio.broker or "paper").lower()
        if broker != "paper":
            ok, why = self.live_gate()
            if not ok:
                return False, f"{why}; broker '{broker}' order refused"
        if getattr(portfolio, "stale", False) or not portfolio.equity > 0:
            # A failed broker read is not a 100 % drawdown: never feed it to observe(), never trade on it.
            return False, "broker unavailable: portfolio could not be read; order skipped"
        self.observe(portfolio.equity, portfolio.ts)
        sym = str(order.symbol).upper()
        if is_future(sym):
            return False, FUTURES_REJECT_MSG
        if not is_tradable(sym, self.tradable):
            return False, f"{sym} is not a tradable instrument (R2: cash oil funds only: {', '.join(self.tradable)})"
        current = self._current_qty(portfolio, sym)
        if order.side == "sell":
            if order.qty > current + 1e-9:
                return False, (f"sell {order.qty:g} {sym} exceeds the {max(current, 0):g} held "
                               f"(R2: long only, no short selling)")
            return True, "ok (reducing position)"          # also while halted: the brake must never lock the oil in
        if self.halted:
            return False, f"bot halted: {self.halt_reason}"
        if current < 0 and order.qty <= -current + 1e-9:
            return True, "ok (reducing position)"          # covering a legacy short is a reduction

        if self.daily_loss_hit(portfolio.equity):
            pnl = self.daily_pnl(portfolio.equity)
            return False, (f"daily loss limit: today's P&L {pnl:,.0f} is below "
                           f"-{self.daily_loss_limit_pct:.1%} of start-of-day equity {self.start_of_day_equity:,.0f}")

        fill_price = float(price) + tick_size(sym)         # paper fills one tick against the buyer; be conservative
        gross_other = gross_exposure([p for p in portfolio.positions if p.symbol != sym])
        return check_rules(sym, order.side, float(order.qty), fill_price, cash=float(portfolio.cash), held_qty=current,
                           gross_other=gross_other, equity=float(portfolio.equity), max_gross_pct=self.max_gross_pct,
                           max_notional_pct=self.max_notional_pct, tradable=self.tradable)

    def size_for(self, signal_value: float, equity: float, price: float, symbol: str,
                 cash: Optional[float] = None) -> int:
        """Whole shares whose cost is ``min(1, |signal_value|)`` of the ceiling (the smaller of the per-instrument
        and whole-account caps) and never more than ``cash`` can pay for at ``price + tick`` (R1).

        Cash oil funds trade in whole shares, so a $100k account at USO 75 targets 1,333 shares at full strength.
        Futures return 0: they are not tradable (R1).
        """
        if price is None or price <= 0 or equity <= 0 or is_future(symbol):
            return 0
        frac = min(1.0, abs(float(signal_value)))
        cap = min(self.max_notional_pct, self.max_gross_pct) * equity * frac
        unit = (price + tick_size(symbol)) * multiplier(symbol)     # a market buy fills one tick above the mark
        if unit <= 0:
            return 0
        qty = int(cap // unit)
        if cash is not None:
            qty = min(qty, int(max(float(cash), 0.0) // unit))
        return max(qty, 0)

    # ------------------------------------------------------------------ persistence helpers
    def state(self) -> dict[str, Any]:
        return {"halted": self.halted, "halt_reason": self.halt_reason, "peak_equity": self.peak_equity,
                "start_of_day_equity": self.start_of_day_equity, "day": self.day.isoformat() if self.day else None,
                "last_equity": self.last_equity}

    def load_state(self, d: dict[str, Any]) -> None:
        self.halted = bool(d.get("halted", False))
        self.halt_reason = str(d.get("halt_reason", "") or "")
        self.peak_equity = d.get("peak_equity")
        self.start_of_day_equity = d.get("start_of_day_equity")
        self.last_equity = d.get("last_equity")
        self.day = date.fromisoformat(d["day"]) if d.get("day") else None

    @staticmethod
    def _current_qty(portfolio: Portfolio, symbol: str) -> float:
        for p in portfolio.positions:
            if p.symbol == symbol:
                return float(p.qty)
        return 0.0


__all__ = ["RiskManager", "check_rules", "clamp_pct", "gross_exposure", "ZERO_HALT_KEY", "ZERO_HALT_VALUE",
           "ZERO_HALT_MSG", "LIVE_VERDICT_REQUIRED"]
