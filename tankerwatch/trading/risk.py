"""Risk manager: position sizing, notional caps, daily loss limit, drawdown kill switch, live lock.

All limits are read from ``settings`` under ``trading.*``:

``max_notional_pct``    max |position notional| per instrument as a fraction of equity (0.25)
``daily_loss_limit_pct`` stop opening risk once today's P&L <= -2% of start-of-day equity
``max_drawdown_pct``    kill switch: equity 10% below its peak halts the bot until ``reset()``
``live_enabled`` / ``live_ack``  both required before any order may leave the paper broker

Reducing orders (ones that shrink an existing position) are always allowed unless the kill switch
has fired, so the bot can always get flat.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional

from ..config import Settings, settings as default_settings
from ..models import Order, Portfolio
from .broker import LIVE_ACK_PHRASE, is_future, multiplier, notional, side_sign


class RiskManager:
    """Stateful gatekeeper consulted before every order and on every portfolio observation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or default_settings
        self.halted = False
        self.halt_reason = ""
        self.peak_equity: Optional[float] = None
        self.start_of_day_equity: Optional[float] = None
        self.day: Optional[date] = None
        self.last_equity: Optional[float] = None

    # ------------------------------------------------------------------ settings accessors
    @property
    def max_notional_pct(self) -> float:
        return float(self.settings.get("trading.max_notional_pct", 0.75))

    @property
    def min_trade_strength(self) -> float:
        """Signal strength from which a single contract is traded even if the scaled size rounds to zero."""
        return float(self.settings.get("trading.min_trade_strength", 0.15))

    @property
    def futures_margin_per_contract(self) -> float:
        """Rough exchange initial margin per futures contract (CL ~ $6-7k); equity must cover it."""
        return float(self.settings.get("trading.futures_margin_per_contract", 7000.0))

    @property
    def daily_loss_limit_pct(self) -> float:
        return float(self.settings.get("trading.daily_loss_limit_pct", 0.02))

    @property
    def max_drawdown_pct(self) -> float:
        return float(self.settings.get("trading.max_drawdown_pct", 0.10))

    def live_allowed(self) -> bool:
        """True only when both the boolean flag and the typed acknowledgement are present."""
        enabled = self.settings.get("trading.live_enabled", False)
        enabled = enabled if isinstance(enabled, bool) else str(enabled).strip().lower() in ("1", "true", "yes")
        ack = str(self.settings.get("trading.live_ack", "") or "").strip()
        return bool(enabled) and ack == LIVE_ACK_PHRASE

    # ------------------------------------------------------------------ observation
    def observe(self, equity: float, ts: Optional[datetime] = None) -> bool:
        """Feed the latest equity; rolls the daily baseline, tracks the peak and trips the kill switch.

        Returns True when persistent state changed (new day, new peak, halt), so callers can persist it.
        Non-positive / non-finite equity is a broken broker read, not a 100 % loss: it is ignored.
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
        """Return ``(ok, reason)`` for ``order`` given the current ``portfolio`` and ``price``."""
        if order.qty <= 0:
            return False, "quantity must be positive"
        if price is None or price <= 0:
            return False, f"no valid price for {order.symbol}"
        broker = (order.broker or portfolio.broker or "paper").lower()
        if broker != "paper" and not self.live_allowed():
            return False, (f"live-trading lock: broker '{broker}' requires trading.live_enabled=true and "
                           f"trading.live_ack='{LIVE_ACK_PHRASE}' in config")
        if getattr(portfolio, "stale", False) or not portfolio.equity > 0:
            # A failed broker read is not a 100 % drawdown: never feed it to observe(), never trade on it.
            return False, "broker unavailable: portfolio could not be read; order skipped"
        self.observe(portfolio.equity, portfolio.ts)
        if self.halted:
            return False, f"bot halted: {self.halt_reason}"

        current = self._current_qty(portfolio, order.symbol)
        new_qty = current + side_sign(order.side) * order.qty
        reducing = abs(new_qty) < abs(current) and (current == 0 or (new_qty == 0) or (new_qty > 0) == (current > 0))
        if reducing:
            return True, "ok (reducing position)"

        if self.daily_loss_hit(portfolio.equity):
            pnl = self.daily_pnl(portfolio.equity)
            return False, (f"daily loss limit: today's P&L {pnl:,.0f} is below "
                           f"-{self.daily_loss_limit_pct:.1%} of start-of-day equity {self.start_of_day_equity:,.0f}")

        cap = self.max_notional_pct * max(portfolio.equity, 0.0)
        resulting = notional(order.symbol, new_qty, price)
        if resulting > cap + 1e-9:
            return False, (f"notional cap: resulting {order.symbol} position {abs(new_qty):g} x {price:.2f} x "
                           f"{multiplier(order.symbol):g} = ${resulting:,.0f} exceeds {self.max_notional_pct:.0%} "
                           f"of equity (${cap:,.0f})")
        return True, "ok"

    def size_for(self, signal_value: float, equity: float, price: float, symbol: str) -> int:
        """Integer quantity whose notional is ``min(1, |signal_value|)`` of the per-instrument cap.

        Futures are lumpy: one CL contract is ~$70k, so on a $100k account the scaled size is almost always
        0.x contracts. When it rounds to zero but the signal is at least ``trading.min_trade_strength``, one
        whole contract fits under the notional cap and equity covers ``trading.futures_margin_per_contract``,
        a single contract is traded instead of nothing. The cap itself is never exceeded.
        """
        if price is None or price <= 0 or equity <= 0:
            return 0
        frac = min(1.0, abs(float(signal_value)))
        cap = self.max_notional_pct * equity * frac
        unit = price * multiplier(symbol)
        if unit <= 0:
            return 0
        qty = int(cap // unit)
        if qty == 0 and is_future(symbol) and frac >= self.min_trade_strength > 0 \
                and unit <= self.max_notional_pct * equity + 1e-9 and equity >= self.futures_margin_per_contract:
            qty = 1
        return qty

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


__all__ = ["RiskManager"]
