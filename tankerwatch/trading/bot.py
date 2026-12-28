"""Strategy loop: signal -> target position -> risk-checked orders through the configured broker.

Flow
----
* ``start()`` builds the broker named in ``trading.broker`` (paper default), connects it, primes
  marks from stored prices and subscribes to the ``signal`` and ``price`` bus topics.
* ``on_price`` forwards marks to the broker (paper fills happen here) and lets the risk manager
  observe equity; a tripped drawdown kill switch halts the bot.
* ``on_signal`` sizes a target position (``risk.size_for(strength, equity, price, symbol)`` times
  the signal sign), diffs it against the current exposure and submits the delta as a market order
  if the risk manager approves.
* ``submit()`` is the manual path used by the UI; it goes through the same risk check.
* The bot trades the paper account ``'bot'`` only (``TradingBot.ACCOUNT``); the founders' named
  practice accounts are reached directly through the paper broker (see ``api.py``).
* Every decision is published on the ``log`` topic as ``{ts, level, source: 'bot', text}``.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from ..bus import bus
from ..config import Settings, settings as default_settings
from ..db import Database
from ..models import Order, Portfolio, PricePoint, Signal, TradingPosition, utcnow
from .broker import (BROKER_NAMES, Broker, BrokerError, BrokerUnavailable, OrderRejected, new_order_id,
                     price_symbol)
from .paper import PaperBroker
from .risk import RiskManager

log = logging.getLogger("tankerwatch.trading.bot")

RISK_STATE_KEY = "bot:risk_state"


def make_broker(name: str, db: Database, settings: Settings) -> Broker:
    """Instantiate the broker for ``name`` (``paper`` | ``alpaca`` | ``ibkr``)."""
    name = (name or "paper").lower()
    if name == "paper":
        accounts = settings.get("trading.paper_accounts") or None
        return PaperBroker(db, float(settings.get("trading.starting_cash", 100_000.0)), accounts=accounts)
    if name == "alpaca":
        from .alpaca import AlpacaBroker
        return AlpacaBroker(db, settings)
    if name == "ibkr":
        from .ibkr import IBKRBroker
        return IBKRBroker(db, settings)
    raise ValueError(f"unknown broker '{name}'; expected one of {BROKER_NAMES}")


class TradingBot:
    """Single strategy instance that turns signals into positions on one instrument."""

    #: How often (seconds) to re-observe equity for remote brokers (paper is observed every tick).
    REMOTE_OBSERVE_SECONDS = 15.0
    #: The only paper account the signal bot ever trades.
    ACCOUNT = "bot"

    def __init__(self, db: Database, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or default_settings
        self.risk = RiskManager(self.settings)
        self.broker: Broker = make_broker(str(self.settings.get("trading.broker", "paper")), db, self.settings)
        self.running = False
        self.last_signal: Optional[Signal] = None
        self.last_prices: dict[str, float] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()
        self._last_observe: Optional[datetime] = None
        self._connected = False

    # ------------------------------------------------------------------ properties
    @property
    def instrument(self) -> str:
        return str(self.settings.get("trading.instrument", "CL=F"))

    @property
    def halted(self) -> bool:
        return self.risk.halted

    @property
    def halt_reason(self) -> str:
        return self.risk.halt_reason

    # ------------------------------------------------------------------ lifecycle
    async def connect(self) -> bool:
        """Connect the broker (idempotent). Returns False and logs when the venue is unavailable."""
        if self._connected:
            return True
        try:
            await self.broker.connect()
        except BrokerUnavailable as e:
            await self._log("error", f"broker '{self.broker.name}' unavailable: {e}")
            return False
        except Exception as e:  # noqa: BLE001
            await self._log("error", f"broker '{self.broker.name}' failed to connect: {type(e).__name__}: {e}")
            return False
        self._connected = True
        await self._load_risk_state()
        await self._prime_marks()
        return True

    async def start(self) -> None:
        """Connect, subscribe to the bus and begin acting on signals."""
        if self.running:
            return
        if not await self.connect():
            await self._log("error", "bot not started: broker unavailable")
            return
        if self.halted:
            await self._log("warn", f"bot started in HALTED state: {self.halt_reason} (call reset to resume)")
        self._unsubs = [bus.subscribe("signal", self.on_signal), bus.subscribe("price", self.on_price)]
        self.running = True
        await self._log("info", f"bot started: broker={self.broker.name} instrument={self.instrument} "
                                f"cap={self.risk.max_notional_pct:.0%} dailyloss={self.risk.daily_loss_limit_pct:.1%} "
                                f"maxdd={self.risk.max_drawdown_pct:.0%}")
        await self._publish_portfolio()
        await self._act_on_latest_signal()

    #: A stored signal older than this (relative to ``utcnow``) is not acted on at start-up.
    START_SIGNAL_MAX_AGE = timedelta(days=2)

    async def _act_on_latest_signal(self) -> None:
        """Apply the most recent stored signal so a freshly started bot does not sit idle until the next one."""
        try:
            sigs = await self.db.signals(limit=1)
        except Exception as e:  # noqa: BLE001
            log.debug("could not read stored signals: %s", e)
            return
        if not sigs:
            return
        sig = sigs[-1]
        age = utcnow() - sig.ts
        if age > self.START_SIGNAL_MAX_AGE:
            await self._log("info", f"latest stored signal is {age.days}d old; waiting for a fresh one")
            return
        await self._log("info", f"applying latest stored signal ({sig.direction}, strength {sig.strength:.2f}, "
                                f"{sig.ts.isoformat(timespec='minutes')})")
        await self.on_signal("signal", sig)

    async def stop(self) -> None:
        if not self.running and not self._unsubs:
            return
        for unsub in self._unsubs:
            unsub()
        self._unsubs = []
        self.running = False
        await self._save_risk_state()
        await self._log("info", "bot stopped")
        await self._publish_portfolio()

    async def reset(self) -> None:
        """Clear the drawdown kill switch (manual action from the UI)."""
        equity = await self._equity()
        self.risk.reset(equity)
        await self._save_risk_state()
        await self._log("warn", f"kill switch reset by operator; peak equity restarted at {equity:,.2f}")

    async def reset_paper(self) -> None:
        """Wipe all paper-trading state (orders, fills, equity curve) and start from scratch."""
        was_running = self.running
        if was_running:
            await self.stop()
        # Only the bot's own account is wiped; the founders' named paper accounts are left alone.
        await self.db.clear_trading(self.ACCOUNT)
        await self.db.conn.execute("DELETE FROM kv WHERE key=?", (RISK_STATE_KEY,))
        await self.db.conn.commit()
        if isinstance(self.broker, PaperBroker):
            await self.broker.reset(self.ACCOUNT)
            await self.broker.connect()
        self.risk = RiskManager(self.settings)
        self.last_signal = None
        await self._log("warn", "paper account reset: orders, fills and equity history cleared")
        if was_running:
            await self.start()
        else:
            await self._publish_portfolio()

    # ------------------------------------------------------------------ bus handlers
    async def on_price(self, topic: str, price: PricePoint) -> None:
        """Forward marks to the broker and observe equity for the risk manager."""
        if not isinstance(price, PricePoint) or price.close is None:
            return
        self.last_prices[price.symbol] = float(price.close)
        try:
            await self.broker.mark(price.symbol, float(price.close))
        except Exception as e:  # noqa: BLE001
            log.warning("mark failed: %s", e)
            return
        if price.symbol != price_symbol(self.instrument) or not self._connected:   # MCL=F observes CL=F
            return
        now = utcnow()
        if self.broker.name != "paper" and self._last_observe and \
                (now - self._last_observe).total_seconds() < self.REMOTE_OBSERVE_SECONDS:
            return
        self._last_observe = now
        was_halted = self.risk.halted
        try:
            equity = await self._equity()
        except BrokerError as e:
            await self._log("warn", f"could not read equity: {e}")
            return
        self.risk.observe(equity, now)
        if self.risk.halted and not was_halted:
            await self._log("error", f"KILL SWITCH: {self.risk.halt_reason}")
            await self._save_risk_state()
            await self._publish_portfolio()

    async def on_signal(self, topic: str, signal: Signal) -> None:
        """Translate a signal into a target position and submit the delta."""
        if not isinstance(signal, Signal):
            return
        self.last_signal = signal
        if not self.running:
            await self._log("debug", f"signal {signal.direction} {signal.value:+.2f} ignored: bot not running")
            return
        if self.halted:
            await self._log("warn", f"signal {signal.direction} ignored: bot halted ({self.halt_reason})")
            return
        async with self._lock:
            symbol = self.instrument
            price = await self._price(symbol)
            if not price:
                await self._log("warn", f"signal {signal.direction} ignored: no price for {symbol} yet")
                return
            equity = await self._equity()
            sign = {"long": 1, "short": -1}.get(signal.direction, 0)
            strength = signal.strength if signal.strength > 0 else min(1.0, abs(signal.value))
            target = sign * self.risk.size_for(strength, equity, price, symbol) if sign else 0
            current = await self._exposure(symbol)
            diff = target - current
            await self._log("info", f"signal {signal.name} {signal.direction} value={signal.value:+.2f} "
                                    f"strength={strength:.2f} -> target {target:+d} {symbol} (have {current:+g}) @ {price:.2f}")
            if abs(diff) < 1e-9:
                await self._log("debug", "no trade: already at target")
                return
            order = Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side="buy" if diff > 0 else "sell",
                          qty=abs(round(diff, 4)), type="market", broker=self.broker.name, account=self.ACCOUNT,
                          note=f"signal {signal.name} {signal.direction} {signal.value:+.2f}")
            await self._risk_and_submit(order, price)

    # ------------------------------------------------------------------ manual path
    async def submit(self, order: Order) -> Order:
        """UI-driven order: same risk gate as the bot. Raises :class:`OrderRejected` on refusal."""
        if not await self.connect():
            raise BrokerUnavailable(f"broker '{self.broker.name}' unavailable")
        if not order.id:
            order.id = new_order_id()
        order.broker = self.broker.name
        order.account = self.ACCOUNT          # the bot's path always trades the bot's account
        order.note = order.note or "manual"
        price = order.limit_price or await self._price(order.symbol)
        if not price:
            raise OrderRejected(f"no price for {order.symbol} yet")
        async with self._lock:
            return await self._risk_and_submit(order, float(price), raise_on_reject=True)

    async def _risk_and_submit(self, order: Order, price: float, raise_on_reject: bool = False) -> Order:
        portfolio = await self.portfolio()
        ok, reason = self.risk.check(order, portfolio, price)
        if not ok:
            order.status = "rejected"
            order.note = (order.note + " | " if order.note else "") + reason
            await self.db.upsert_order(order)
            await bus.publish("order", order)
            await self._log("warn", f"order REJECTED {order.side} {order.qty:g} {order.symbol}: {reason}")
            if self.risk.halted:
                await self._save_risk_state()
            if raise_on_reject:
                raise OrderRejected(reason)
            return order
        try:
            order = await self.broker.submit(order)
        except OrderRejected as e:
            await self._log("warn", f"broker rejected {order.side} {order.qty:g} {order.symbol}: {e}")
            if raise_on_reject:
                raise
            return order
        except BrokerError as e:
            await self._log("error", f"broker error on {order.side} {order.qty:g} {order.symbol}: {e}")
            if raise_on_reject:
                raise
            return order
        await self._log("info", f"order {order.status}: {order.side} {order.qty:g} {order.symbol} {order.type} "
                                f"via {order.broker} ({reason})")
        await self._publish_portfolio()
        return order

    # ------------------------------------------------------------------ portfolio
    async def portfolio(self) -> Portfolio:
        """Snapshot used by the UI and the risk manager."""
        if not self._connected:
            cash = float(self.settings.get("trading.starting_cash", 100_000.0)) if self.broker.name == "paper" else 0.0
            positions: list[TradingPosition] = []
            equity = cash
        else:
            try:
                cash = float(await self.broker.cash())
                positions = await self.broker.positions()
                equity = await self._equity(positions, cash)
            except BrokerError as e:
                await self._log("warn", f"portfolio read failed: {e}")
                cash, positions, equity = 0.0, [], 0.0
        return Portfolio(ts=utcnow(), cash=round(cash, 2), equity=round(equity, 2), positions=positions,
                         daily_pnl=round(self.risk.daily_pnl(equity), 2), max_drawdown=round(self.risk.drawdown(equity), 4),
                         broker=self.broker.name, bot_running=self.running, halted=self.halted,
                         halt_reason=self.halt_reason, account=self.ACCOUNT)

    async def _equity(self, positions: Optional[list[TradingPosition]] = None, cash: Optional[float] = None) -> float:
        fn = getattr(self.broker, "equity", None)
        if fn is not None:
            return float(await fn())
        cash = float(await self.broker.cash()) if cash is None else cash
        positions = await self.broker.positions() if positions is None else positions
        return cash + sum(p.unrealized_pnl for p in positions)

    async def _exposure(self, symbol: str) -> float:
        fn = getattr(self.broker, "exposure", None)
        if fn is not None:
            return float(await fn(symbol))
        return sum(p.qty for p in await self.broker.positions() if p.symbol == symbol)

    async def _price(self, symbol: str) -> Optional[float]:
        if symbol in self.last_prices:
            return self.last_prices[symbol]
        pp = await self.db.latest_price(symbol)
        if pp is not None:
            self.last_prices[symbol] = float(pp.close)
            await self.broker.mark(symbol, float(pp.close))
            return float(pp.close)
        return None

    async def _prime_marks(self) -> None:
        for symbol in {self.instrument, "CL=F", "BZ=F", "USO", "BNO"}:
            pp = await self.db.latest_price(symbol)
            if pp is not None:
                self.last_prices[symbol] = float(pp.close)
                await self.broker.mark(symbol, float(pp.close))

    # ------------------------------------------------------------------ persistence of risk state
    async def _load_risk_state(self) -> None:
        raw = await self.db.get_kv(RISK_STATE_KEY)
        if raw:
            try:
                self.risk.load_state(json.loads(raw))
            except Exception as e:  # noqa: BLE001
                log.warning("ignoring corrupt risk state: %s", e)

    async def _save_risk_state(self) -> None:
        await self.db.set_kv(RISK_STATE_KEY, json.dumps(self.risk.state(), default=str))

    # ------------------------------------------------------------------ logging
    async def _publish_portfolio(self) -> None:
        try:
            await bus.publish("status", await self.portfolio())
        except Exception as e:  # noqa: BLE001
            log.debug("portfolio publish failed: %s", e)

    async def _log(self, level: str, text: str) -> None:
        entry: dict[str, Any] = {"ts": datetime.now(timezone.utc).isoformat(), "level": level, "source": "bot", "text": text}
        getattr(log, {"warn": "warning"}.get(level, level), log.info)(text)
        await bus.publish("log", entry)


_bot: Optional[TradingBot] = None


def get_bot(db: Database) -> TradingBot:
    """Process-wide singleton (created lazily for the given database)."""
    global _bot
    if _bot is None or _bot.db is not db:
        _bot = TradingBot(db)
    return _bot


async def reset_paper(db: Database) -> None:
    """Module-level convenience: wipe the paper account of the singleton bot."""
    await get_bot(db).reset_paper()


__all__ = ["TradingBot", "get_bot", "reset_paper", "make_broker"]
