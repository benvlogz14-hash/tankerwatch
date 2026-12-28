"""Strategy loop: signal -> target position -> risk-checked orders through the configured broker.

The founders' rules (SPEC Addendum 3) shape every step:

* **R1/R2** the bot trades one cash oil fund (``trading.instrument``, default ``USO``), long-only, whole
  shares, never more than cash can pay for.  A bullish signal buys up to the ceiling; a bearish or neutral
  signal sells to cash and waits.  Futures are signal/reference symbols only.
* **R3** when marks push the ``bot`` book's gross exposure above ``trading.max_gross_pct`` x equity the bot
  places a ``trim`` sell back under the ceiling on the next price tick (even while the drawdown kill switch
  is on; manual accounts only get a warning in the UI).
* **R4** any paper account at zero equity (or the bot's own live equity <= 0) stops the bot and refuses
  every order until ``POST /api/trading/reset_halt``.
* **R5** before *any* order (signal, trim, flatten) the bot builds the pre-trade briefing
  (:func:`build_briefing`: Donald's ``analytics.briefing`` when installed, else ``analytics.briefing_fallback``).
  Not ready -> no order, blockers logged, bus topic ``briefing`` published.  The briefing is stored with the
  order (``Order.briefing_json``).  A cached price older than the briefing threshold is never traded on.
* **R6/R7** kv ``practice:started_at`` is set only by the scheduler's gated real-day counter (first live AIS
  position + live, non-simulated price; never by a paper trade, never on simulated or replayed data);
  :func:`practice_report` scores the practice run against buy-and-hold USO over that window on the wall clock,
  and a live order additionally needs its verdict ``eligible``. ``reset_paper`` restarts the whole protocol
  (clears the clock, the real-day counter and the last counted day) and records the reset in kv ``practice:resets``.

Flow
----
* ``start()`` builds the broker named in ``trading.broker`` (paper default), connects it, primes
  marks from stored prices and subscribes to the ``signal`` and ``price`` bus topics.
* ``on_price`` forwards marks to the broker (paper fills happen here), lets the risk manager observe
  equity, runs the zero-halt and trim checks.
* ``on_signal`` sizes a target position (``risk.size_for``), diffs it against the current exposure and
  submits the delta as a market order if the briefing is ready and the risk manager approves.
* ``submit()`` is the manual path used by the UI for the bot's own book; it goes through the same gates.
* The bot trades the paper account ``'bot'`` only (``TradingBot.ACCOUNT``); the founders' named practice
  accounts are reached directly through the paper broker (see ``api.py``), which applies R1-R4 itself.
* During a replay the paper broker answers for the ``bot`` account's *replay* book (fresh at ``starting_cash``,
  finding 3), so the R3 trim and the R4 checks operate on the active book; a replay book at zero halts the
  replay (``paper.PaperBroker.halt_replay``), never the practice account.
* Working (accepted but unfilled) orders are tracked per symbol and counted in the exposure the signal is
  diffed against; their status is refreshed from the broker before every decision.
* A broker that cannot be read returns a ``Portfolio(stale=True)``; the risk manager never sees it
  (no false drawdown kill switch) and no order is placed on it.
* Every decision is published on the ``log`` topic as ``{ts, level, source: 'bot', text}``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from ..bus import bus
from ..config import Settings, settings as default_settings
from ..db import Database
from ..models import Order, Portfolio, PricePoint, Signal, TradingPosition, read_cap, realnow, utcnow
from .broker import (BROKER_NAMES, TRADABLE_DEFAULT, Broker, BrokerError, BrokerUnavailable, OrderRejected,
                     is_future, multiplier, new_order_id, price_symbol, tick_size)
from .paper import PaperBroker
from .risk import ZERO_HALT_KEY, ZERO_HALT_MSG, ZERO_HALT_VALUE, RiskManager, gross_exposure

log = logging.getLogger("tankerwatch.trading.bot")

RISK_STATE_KEY = "bot:risk_state"
PRACTICE_STARTED_KEY = "practice:started_at"
PRACTICE_REAL_DAYS_KEY = "practice:real_days"
PRACTICE_LAST_REAL_DAY_KEY = "practice:last_real_day"
#: JSON list of ``{ts, started_at, real_days}``: every paper reset, so the report can never hide a wiped run.
PRACTICE_RESETS_KEY = "practice:resets"
#: SQL predicate: a price row that did not come from the simulator (``simulator:tick``, ``simulator:1d``, ``sim*``).
_REAL_PRICE_SQL = "LOWER(COALESCE(source, '')) NOT LIKE 'sim%'"
#: R6: the first two weeks are a health check; real money needs >= 90 days on real data.
HEALTH_CHECK_DAYS = 14
PRACTICE_REAL_DAYS_REQUIRED = 90
#: Target-vs-exposure differences smaller than this (in shares) are "at target".
AT_TARGET_TOLERANCE = 0.5
WORKING_STATUSES = ("new", "submitted", "partial")


def make_broker(name: str, db: Database, settings: Settings) -> Broker:
    """Instantiate the broker for ``name`` (``paper`` | ``alpaca`` | ``ibkr``)."""
    name = (name or "paper").lower()
    if name == "paper":
        accounts = settings.get("trading.paper_accounts") or None
        return PaperBroker(db, float(settings.get("trading.starting_cash", 100_000.0)), accounts=accounts,
                           settings=settings)
    if name == "alpaca":
        from .alpaca import AlpacaBroker
        return AlpacaBroker(db, settings)
    if name == "ibkr":
        from .ibkr import IBKRBroker
        return IBKRBroker(db, settings)
    raise ValueError(f"unknown broker '{name}'; expected one of {BROKER_NAMES}")


def set_if_field(obj: Any, name: str, value: Any) -> bool:
    """Set ``obj.name = value`` only when the (pydantic) model declares the field; returns True when set.

    Lets the bot stamp ``briefing_json`` / ``kind`` on an :class:`Order` without depending on the shared
    ``models.py`` having grown those fields yet (see docs/TRADING_RISK.md, "Integration surface").
    """
    fields = getattr(type(obj), "model_fields", None)
    if fields is not None and name not in fields:
        return False
    try:
        setattr(obj, name, value)
    except (AttributeError, ValueError, TypeError):
        return False
    return True


def _not_ready(symbol: str, blockers: list[str], implementation: str) -> dict[str, Any]:
    return {"ready": False, "blockers": blockers, "sources": {}, "simulated": default_settings.data_mode == "simulation",
            "summary": "Briefing NOT ready for %s: %s." % (symbol, "; ".join(blockers)), "ts": utcnow().isoformat(),
            "symbol": symbol, "implementation": implementation}


async def build_briefing(db: Database, symbol: str) -> dict[str, Any]:
    """R5 pre-trade briefing for ``symbol`` as a plain dict with an ``implementation`` tag.

    Uses Donald's ``tankerwatch.analytics.briefing.build(db, symbol)`` when that module is installed, else
    ``tankerwatch.analytics.briefing_fallback``.  Never raises: a failing implementation is a not-ready
    briefing whose blocker names the error.
    """
    impl_name = "donald"
    try:
        from ..analytics import briefing as impl  # type: ignore[attr-defined]
    except ImportError:
        from ..analytics import briefing_fallback as impl  # type: ignore[no-redef]
        impl_name = "fallback"
    try:
        b = await impl.build(db, symbol)
    except Exception as e:  # noqa: BLE001
        log.warning("briefing (%s) failed for %s: %s", impl_name, symbol, e)
        return _not_ready(symbol, [f"briefing failed: {type(e).__name__}: {e}"], impl_name)
    if not isinstance(b, dict):
        to_dict = getattr(b, "model_dump", None) or getattr(b, "to_dict", None)
        b = to_dict() if to_dict else dict(getattr(b, "__dict__", {}))
    out = dict(b)
    out.setdefault("ready", bool(out.get("ok", False)))
    out.setdefault("blockers", list(out.get("reasons", []) or []))
    out.setdefault("sources", {})
    out.setdefault("simulated", default_settings.data_mode == "simulation")
    out.setdefault("summary", "")
    out.setdefault("ts", utcnow().isoformat())
    out["symbol"] = str(symbol).upper()
    out["implementation"] = impl_name
    if not out["ready"] and not out["blockers"]:
        out["blockers"] = ["briefing reported not ready without reasons"]
    return out


def _active_replay_id() -> Optional[str]:
    """``replay.current_id()`` or ``None``; never raises (the replay module is optional)."""
    try:
        from ..replay import current_id
        return current_id()
    except Exception:  # noqa: BLE001
        return None


def _parse_ts(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def _practice_resets(db: Database) -> list[dict[str, Any]]:
    """The recorded paper resets (kv ``practice:resets``), oldest first; a corrupt value reads as no resets."""
    raw = await db.get_kv(PRACTICE_RESETS_KEY)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


async def practice_report(db: Database, settings: Settings | None = None, bot: "TradingBot | None" = None) -> dict[str, Any]:
    """R6 practice protocol: how long the paper bot has been running on REAL data and how it compares with holding USO.

    ``started_at`` (kv ``practice:started_at``) is written only by the scheduler's gated real-day counter, on
    the first day with a live AIS position **and** a live, non-simulated price: a paper trade on simulated or
    replayed data never starts the clock. ``days_elapsed`` is measured on the wall clock (never the simulated
    or replay clock); the benchmark window uses non-simulated prices only. ``real_days`` comes from kv
    ``practice:real_days`` (0 when missing). ``resets`` counts the paper resets recorded in kv ``practice:resets``
    (each one restarted the whole protocol). Verdicts: ``health-check`` (< 14 days), ``running``, or ``eligible``
    (>= 90 real days **and** bot return >= buy-and-hold USO over the same window).
    """
    settings = settings or default_settings
    wall = realnow()
    cap = min(wall, read_cap())                      # never read past a replay's clock (blind replay rule)
    started = _parse_ts(await db.get_kv(PRACTICE_STARTED_KEY))
    try:
        real_days = int(float(await db.get_kv(PRACTICE_REAL_DAYS_KEY) or 0))
    except (TypeError, ValueError):
        real_days = 0
    resets = await _practice_resets(db)
    out: dict[str, Any] = {"started_at": started.isoformat() if started else None, "days_elapsed": 0.0,
                           "real_days": real_days, "bot_return_pct": None, "buy_and_hold_uso_return_pct": None,
                           "beats_benchmark": None, "verdict": "health-check", "benchmark": "USO",
                           "real_days_required": PRACTICE_REAL_DAYS_REQUIRED, "health_check_days": HEALTH_CHECK_DAYS,
                           "resets": len(resets), "last_reset_at": (resets[-1].get("ts") if resets else None),
                           "message": "practice has not started: waiting for the first real-data day "
                                      "(live AIS position + live price); simulated data never counts"}
    if started is None:
        return out
    if _active_replay_id() is not None or started > cap:
        # Blind replay (BR-3): ``started_at`` is the present and the benchmark's first bar sits after the replay
        # clock; both would hand the trader a date and a USO price from their future. The report says so instead.
        out.update({"started_at": None, "days_elapsed": 0.0, "real_days": real_days,
                    "verdict": "unavailable", "replay_id": _active_replay_id(),
                    "message": "practice report unavailable during a blind replay: the protocol's dates and the "
                               "buy-and-hold benchmark lie after the replay clock"})
        return out
    days = max(0.0, (wall - started).total_seconds() / 86400.0)
    out["days_elapsed"] = round(days, 2)
    started_iso = started.astimezone(timezone.utc).isoformat()
    cap_iso = cap.astimezone(timezone.utc).isoformat()
    starting_cash = float(settings.get("trading.starting_cash", 100_000.0))
    # ---- bot return over the window ------------------------------------------------------------------------
    # the practice book only (replay_id NULL): a replay's fresh book never counts towards the practice protocol
    cur = await db.conn.execute(
        "SELECT equity FROM equity_curve WHERE account='bot' AND replay_id IS NULL AND ts>=? ORDER BY ts ASC LIMIT 1",
        (started_iso,))
    row = await cur.fetchone()
    base = float(row[0]) if row and row[0] else starting_cash
    latest: Optional[float] = None
    if bot is not None and getattr(bot, "_connected", False) and _active_replay_id() is None:
        # during a replay the broker answers for the replay book; the practice equity then comes from the ledger
        try:
            latest = float(await bot._equity())
        except Exception as e:  # noqa: BLE001
            log.debug("practice: live equity unavailable: %s", e)
    if latest is None:
        cur = await db.conn.execute(
            "SELECT equity FROM equity_curve WHERE account='bot' AND replay_id IS NULL AND ts<=? ORDER BY ts DESC LIMIT 1",
            (cap_iso,))
        row = await cur.fetchone()
        latest = float(row[0]) if row and row[0] else base
    if base > 0:
        out["bot_return_pct"] = round((latest / base - 1.0) * 100.0, 3)
    # ---- buy-and-hold USO over the same window, real (non-simulated) prices only -----------------------------
    cur = await db.conn.execute(f"SELECT close FROM prices WHERE symbol='USO' AND {_REAL_PRICE_SQL} AND ts>=? AND ts<=? "
                                "ORDER BY ts ASC LIMIT 1", (started_iso, cap_iso))
    first = await cur.fetchone()
    cur = await db.conn.execute(f"SELECT close FROM prices WHERE symbol='USO' AND {_REAL_PRICE_SQL} AND ts<=? "
                                "ORDER BY ts DESC LIMIT 1", (cap_iso,))
    last = await cur.fetchone()
    if first and last and first[0]:
        out["buy_and_hold_uso_return_pct"] = round((float(last[0]) / float(first[0]) - 1.0) * 100.0, 3)
    bot_r, bench_r = out["bot_return_pct"], out["buy_and_hold_uso_return_pct"]
    if bot_r is not None and bench_r is not None:
        out["beats_benchmark"] = bot_r >= bench_r
    # ---- verdict ---------------------------------------------------------------------------------------------
    if days < HEALTH_CHECK_DAYS:
        out["verdict"] = "health-check"
        out["message"] = (f"health check: {days:.1f} of {HEALTH_CHECK_DAYS} days; check that every rule is followed "
                          f"and each decision is explained — P&L is too early to judge")
    elif real_days >= PRACTICE_REAL_DAYS_REQUIRED and out["beats_benchmark"]:
        out["verdict"] = "eligible"
        out["message"] = (f"{real_days} real-data days and the bot ({bot_r:+.2f}%) is at or above buy-and-hold USO "
                          f"({bench_r:+.2f}%); real money may be considered, R1-R5 still apply")
    else:
        out["verdict"] = "running"
        if real_days >= PRACTICE_REAL_DAYS_REQUIRED:
            out["message"] = ("do not use real money: after %d real-data days the bot (%s) did not beat holding USO (%s)"
                              % (real_days, f"{bot_r:+.2f}%" if bot_r is not None else "n/a",
                                 f"{bench_r:+.2f}%" if bench_r is not None else "n/a"))
        else:
            out["message"] = (f"running: {real_days} of {PRACTICE_REAL_DAYS_REQUIRED} real-data days; simulated days "
                              f"never count")
    if resets:
        out["message"] += f"; paper reset {len(resets)}x, protocol restarted at {resets[-1].get('ts')}"
    return out
    days = max(0.0, (now - started).total_seconds() / 86400.0)
    out["days_elapsed"] = round(days, 2)
    started_iso = started.astimezone(timezone.utc).isoformat()
    starting_cash = float(settings.get("trading.starting_cash", 100_000.0))
    # ---- bot return over the window ------------------------------------------------------------------------
    # the practice book only (replay_id NULL): a replay's fresh book never counts towards the practice protocol
    cur = await db.conn.execute(
        "SELECT equity FROM equity_curve WHERE account='bot' AND replay_id IS NULL AND ts>=? ORDER BY ts ASC LIMIT 1",
        (started_iso,))
    row = await cur.fetchone()
    base = float(row[0]) if row and row[0] else starting_cash
    latest: Optional[float] = None
    if bot is not None and getattr(bot, "_connected", False) and _active_replay_id() is None:
        # during a replay the broker answers for the replay book; the practice equity then comes from the ledger
        try:
            latest = float(await bot._equity())
        except Exception as e:  # noqa: BLE001
            log.debug("practice: live equity unavailable: %s", e)
    if latest is None:
        cur = await db.conn.execute(
            "SELECT equity FROM equity_curve WHERE account='bot' AND replay_id IS NULL AND ts<=? ORDER BY ts DESC LIMIT 1",
            (now.astimezone(timezone.utc).isoformat(),))
        row = await cur.fetchone()
        latest = float(row[0]) if row and row[0] else base
    if base > 0:
        out["bot_return_pct"] = round((latest / base - 1.0) * 100.0, 3)
    # ---- buy-and-hold USO over the same window -------------------------------------------------------------
    cur = await db.conn.execute("SELECT close FROM prices WHERE symbol='USO' AND ts>=? ORDER BY ts ASC LIMIT 1",
                                (started_iso,))
    first = await cur.fetchone()
    cur = await db.conn.execute("SELECT close FROM prices WHERE symbol='USO' AND ts<=? ORDER BY ts DESC LIMIT 1",
                                (now.astimezone(timezone.utc).isoformat(),))
    last = await cur.fetchone()
    if first and last and first[0]:
        out["buy_and_hold_uso_return_pct"] = round((float(last[0]) / float(first[0]) - 1.0) * 100.0, 3)
    bot_r, bench_r = out["bot_return_pct"], out["buy_and_hold_uso_return_pct"]
    if bot_r is not None and bench_r is not None:
        out["beats_benchmark"] = bot_r >= bench_r
    # ---- verdict ---------------------------------------------------------------------------------------------
    if days < HEALTH_CHECK_DAYS:
        out["verdict"] = "health-check"
        out["message"] = (f"health check: {days:.1f} of {HEALTH_CHECK_DAYS} days; check that every rule is followed "
                          f"and each decision is explained — P&L is too early to judge")
    elif real_days >= PRACTICE_REAL_DAYS_REQUIRED and out["beats_benchmark"]:
        out["verdict"] = "eligible"
        out["message"] = (f"{real_days} real-data days and the bot ({bot_r:+.2f}%) is at or above buy-and-hold USO "
                          f"({bench_r:+.2f}%); real money may be considered, R1-R5 still apply")
    else:
        out["verdict"] = "running"
        if real_days >= PRACTICE_REAL_DAYS_REQUIRED:
            out["message"] = ("do not use real money: after %d real-data days the bot (%s) did not beat holding USO (%s)"
                              % (real_days, f"{bot_r:+.2f}%" if bot_r is not None else "n/a",
                                 f"{bench_r:+.2f}%" if bench_r is not None else "n/a"))
        else:
            out["message"] = (f"running: {real_days} of {PRACTICE_REAL_DAYS_REQUIRED} real-data days; simulated days "
                              f"never count")
    return out


class TradingBot:
    """Single strategy instance that turns signals into positions on one instrument."""

    #: How often (seconds) to re-observe equity for remote brokers (paper is observed every tick).
    REMOTE_OBSERVE_SECONDS = 15.0
    #: The only paper account the signal bot ever trades.
    ACCOUNT = "bot"
    #: Persist peak / start-of-day equity at most this often while they change (plus on every fill).
    RISK_SAVE_SECONDS = 60.0

    def __init__(self, db: Database, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or default_settings
        self.risk = RiskManager(self.settings)
        self.broker: Broker = make_broker(str(self.settings.get("trading.broker", "paper")), db, self.settings)
        self.running = False
        self.last_signal: Optional[Signal] = None
        self.last_prices: dict[str, float] = {}
        self.last_price_ts: dict[str, datetime] = {}
        self.last_briefing: Optional[dict[str, Any]] = None
        self._unsubs: list[Callable[[], None]] = []
        self._lock = asyncio.Lock()
        self._last_observe: Optional[datetime] = None
        self._last_risk_save: Optional[datetime] = None
        self._connected = False
        self._working: dict[str, Order] = {}        # order id -> accepted-but-unfilled orders at the venue
        self._zero_halted = False
        self._zero_reason = ""
        self._trimming = False
        self._warned_instrument = False

    # ------------------------------------------------------------------ properties
    @property
    def instrument(self) -> str:
        """The cash oil fund the bot trades. A futures symbol in config falls back to USO (R1) with a warning."""
        raw = str(self.settings.get("trading.instrument", TRADABLE_DEFAULT[0]) or TRADABLE_DEFAULT[0]).upper()
        if is_future(raw):
            if not self._warned_instrument:
                self._warned_instrument = True
                log.warning("trading.instrument=%s is a futures contract; futures are not tradable (R1), trading %s",
                            raw, TRADABLE_DEFAULT[0])
            return TRADABLE_DEFAULT[0]
        return raw

    @property
    def halted(self) -> bool:
        return self.risk.halted or self._zero_halted

    @property
    def halt_reason(self) -> str:
        if self._zero_halted:
            return self._zero_reason or ZERO_HALT_MSG
        return self.risk.halt_reason

    @property
    def zero_halted(self) -> bool:
        return self._zero_halted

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
        if await self._zero_flag_set():
            self._zero_halted = True
            self._zero_reason = getattr(self.broker, "zero_halt_detail", "") or ZERO_HALT_MSG
        return True

    async def start(self) -> None:
        """Connect, subscribe to the bus and begin acting on signals (refused while the zero halt is set)."""
        if self.running:
            return
        if not await self.connect():
            await self._log("error", "bot not started: broker unavailable")
            return
        if self._zero_halted or await self._zero_flag_set():
            self._zero_halted = True
            await self._log("error", f"bot not started: {self.halt_reason}")
            await self._publish_portfolio()
            return
        if self.risk.halted:
            await self._log("warn", f"bot started in HALTED state: {self.halt_reason} (call reset to resume)")
        self._unsubs = [bus.subscribe("signal", self.on_signal), bus.subscribe("price", self.on_price)]
        self.running = True
        await self._log("info", f"bot started: broker={self.broker.name} instrument={self.instrument} "
                                f"ceiling={self.risk.max_gross_pct:.0%} of equity (R3) long-only cash fund (R1/R2) "
                                f"dailyloss={self.risk.daily_loss_limit_pct:.1%} maxdd={self.risk.max_drawdown_pct:.0%}")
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
        """Clear the drawdown kill switch (manual action from the UI). The zero halt (R4) is *not* touched."""
        equity = await self._equity()
        self.risk.reset(equity)
        await self._save_risk_state()
        await self._log("warn", f"kill switch reset by operator; peak equity restarted at {equity:,.2f}")

    async def clear_zero_halt(self) -> None:
        """Founder action (``POST /api/trading/reset_halt``): clear the R4 flag here and on the paper broker."""
        was = self._zero_halted or await self._zero_flag_set()
        self._zero_halted = False
        self._zero_reason = ""
        clearer = getattr(self.broker, "clear_zero_halt", None)
        if clearer is not None:
            await clearer()
        else:
            await self.db.set_kv(ZERO_HALT_KEY, "")
        if was:
            await self._log("warn", "zero halt cleared by a founder; the bot stays stopped until started again")
        else:
            await self._log("info", "reset_halt: no zero halt was set; nothing to clear")
        await self._publish_portfolio()

    async def reset_paper(self) -> None:
        """Wipe all paper-trading state (orders, fills, equity curve) and start from scratch."""
        was_running = self.running
        if was_running:
            await self.stop()
        # Only the bot's own account is wiped; the founders' named paper accounts are left alone.
        await self.db.clear_trading(self.ACCOUNT)
        # R6/R7: a reset wipes the bot's track record, so the WHOLE practice protocol restarts: the clock, the
        # real-day counter and the last counted day go together (a verdict is never computed over a window shorter
        # than the counted real days), and the reset itself is recorded so the report can show it.
        started_before = await self.db.get_kv(PRACTICE_STARTED_KEY)
        real_days_before = await self.db.get_kv(PRACTICE_REAL_DAYS_KEY)
        resets = await _practice_resets(self.db)
        resets.append({"ts": realnow().isoformat(), "started_at": started_before,
                       "real_days": int(float(real_days_before or 0)) if str(real_days_before or "").strip() else 0})
        await self.db.set_kv(PRACTICE_RESETS_KEY, json.dumps(resets))
        await self.db.conn.execute("DELETE FROM kv WHERE key IN (?, ?, ?, ?)",
                                   (RISK_STATE_KEY, PRACTICE_STARTED_KEY, PRACTICE_REAL_DAYS_KEY, PRACTICE_LAST_REAL_DAY_KEY))
        await self.db.conn.commit()
        if isinstance(self.broker, PaperBroker):
            await self.broker.reset(self.ACCOUNT)
            await self.broker.connect()
        self.risk = RiskManager(self.settings)
        self.last_signal = None
        await self._log("warn", f"paper account reset: orders, fills and equity history cleared; practice protocol "
                                f"restarted (R6: clock and {resets[-1]['real_days']} real-data days cleared, reset #{len(resets)})")
        if was_running:
            await self.start()
        else:
            await self._publish_portfolio()

    async def rebuild_broker(self) -> Broker:
        """Re-create the broker from the current ``trading.broker`` setting (after a config change)."""
        was_running = self.running
        old = self.broker.name
        if was_running:
            await self.stop()
        closer = getattr(self.broker, "close", None)
        if closer is not None:
            try:
                await closer()
            except Exception as e:  # noqa: BLE001
                log.debug("old broker close failed: %s", e)
        self.broker = make_broker(str(self.settings.get("trading.broker", "paper")), self.db, self.settings)
        self._connected = False
        self._working = {}
        self.last_prices = {}
        self.last_price_ts = {}
        await self._log("warn", f"broker switched {old} -> {self.broker.name}; bot {'restarting' if was_running else 'stopped'}")
        if was_running:
            await self.start()
        else:
            await self._publish_portfolio()
        return self.broker

    # ------------------------------------------------------------------ bus handlers
    async def on_price(self, topic: str, price: PricePoint) -> None:
        """Forward marks to the broker, observe equity, run the zero-halt (R4) and trim (R3) checks."""
        if not isinstance(price, PricePoint) or price.close is None:
            return
        self.last_prices[price.symbol] = float(price.close)
        self.last_price_ts[price.symbol] = price.ts if price.ts.tzinfo else price.ts.replace(tzinfo=timezone.utc)
        try:
            if isinstance(self.broker, PaperBroker):
                # the bar's timestamp lets a replay fill land on the first bar after the decision
                await self.broker.mark(price.symbol, float(price.close), ts=self.last_price_ts[price.symbol])
            else:
                await self.broker.mark(price.symbol, float(price.close))
        except Exception as e:  # noqa: BLE001
            log.warning("mark failed: %s", e)
            return
        if not self._connected:
            return
        if await self._check_zero_halt():
            return
        if price.symbol != price_symbol(self.instrument):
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
        if not equity > 0:
            await self._log("warn", f"ignoring implausible equity reading {equity!r} from {self.broker.name}")
            return
        changed = self.risk.observe(equity, now)
        if self.risk.halted and not was_halted:
            await self._log("error", f"KILL SWITCH: {self.risk.halt_reason}")
            await self._save_risk_state()
            await self._publish_portfolio()
        elif changed:
            await self._maybe_save_risk_state(now)
        if self._working and self.broker.name != "paper":
            await self._refresh_working()
        await self._maybe_trim(float(price.close))

    async def on_signal(self, topic: str, signal: Signal) -> None:
        """Translate a signal into a long-only target position and submit the delta (after the briefing)."""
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
            if self.broker.name != "paper":
                ok, why = await self._live_gate()
                if not ok:
                    await self._log("warn", f"signal {signal.direction} ignored: {why}")
                    return
            price = await self._price(symbol)
            if not price:
                await self._log("warn", f"signal {signal.direction} ignored: no fresh price for {symbol} (R5)")
                return
            try:
                equity = await self._equity()
                cash = float(await self.broker.cash())
            except BrokerError as e:
                await self._log("warn", f"signal {signal.direction} skipped: could not read equity ({e})")
                return
            if not equity > 0:
                await self._log("warn", f"signal {signal.direction} skipped: implausible equity {equity!r}")
                return
            await self._refresh_working()
            strength = signal.strength if signal.strength > 0 else min(1.0, abs(signal.value))
            if signal.direction == "long":
                target = self.risk.size_for(strength, equity, price, symbol)
            else:
                target = 0          # R2: bearish or neutral -> sell to cash and wait; the bot never shorts
            held = await self._exposure(symbol)
            working = self._working_qty(symbol)
            current = held + working
            diff = target - current
            if diff > 0:
                affordable = int(max(cash, 0.0) // ((price + tick_size(symbol)) * multiplier(symbol)))
                if affordable < diff:
                    diff = affordable
            await self._log("info", f"signal {signal.name} {signal.direction} value={signal.value:+.2f} "
                                    f"strength={strength:.2f} -> target {target:+d} {symbol} (have {held:+g}"
                                    + (f", working {working:+g}" if working else "") + f") @ {price:.2f} cash {cash:,.0f}"
                                    + ("; bearish/neutral: sell to cash and wait" if target == 0 and current > 0 else ""))
            if abs(diff) < AT_TARGET_TOLERANCE:
                await self._log("debug", "no trade: already at target")
                return
            note = f"signal {signal.name} {signal.direction} {signal.value:+.2f}"
            if diff < 0:
                qty = min(abs(diff), max(held, 0.0))          # R2: never sell more than held
                if qty < AT_TARGET_TOLERANCE:
                    await self._log("debug", "no trade: nothing held to sell")
                    return
                order = Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side="sell", qty=round(qty, 4), type="market",
                              broker=self.broker.name, account=self.ACCOUNT, note=note + (" | flatten" if target == 0 else ""))
            else:
                order = Order(id=new_order_id(), ts=utcnow(), symbol=symbol, side="buy", qty=round(diff, 4), type="market",
                              broker=self.broker.name, account=self.ACCOUNT, note=note)
            briefing = await self._briefing_or_block(symbol, f"{order.side} {order.qty:g} {symbol}")
            if briefing is None:
                return
            await self._risk_and_submit(order, price, briefing=briefing)

    # ------------------------------------------------------------------ manual path
    async def submit(self, order: Order) -> Order:
        """UI-driven order for the bot's own book: same gates as the bot. Raises :class:`OrderRejected` on refusal.

        R1 (no futures) and the R7 live lock are checked **before** the broker is contacted: a real-money order
        that the founders have not unlocked is refused with the exact missing condition, whether or not the
        live venue is reachable.
        """
        order.symbol = str(order.symbol).upper()
        if is_future(order.symbol):
            raise OrderRejected("futures are not tradable (R1: never borrow)")
        if self.broker.name != "paper":
            ok, why = await self._live_gate()
            if not ok:
                raise OrderRejected(f"{why}; broker '{self.broker.name}' order refused")
        if not await self.connect():
            raise BrokerUnavailable(f"broker '{self.broker.name}' unavailable")
        if not order.id:
            order.id = new_order_id()
        order.broker = self.broker.name
        order.account = self.ACCOUNT          # the bot's path always trades the bot's account
        order.note = order.note or "manual"
        price = order.limit_price or await self._price(order.symbol)
        if not price:
            raise OrderRejected(f"no fresh price for {order.symbol} (R5: a stale or missing price is never traded on)")
        async with self._lock:
            briefing = await self._briefing_or_block(order.symbol, f"manual {order.side} {order.qty:g} {order.symbol}")
            if briefing is None:
                raise OrderRejected("briefing not ready (R5): " + "; ".join((self.last_briefing or {}).get("blockers", [])))
            return await self._risk_and_submit(order, float(price), raise_on_reject=True, briefing=briefing)

    async def _briefing_or_block(self, symbol: str, what: str) -> Optional[dict[str, Any]]:
        """R5: build the briefing; when not ready log the blockers, publish ``briefing`` and return None."""
        b = await build_briefing(self.db, symbol)
        self.last_briefing = b
        if b.get("ready"):
            return b
        blockers = list(b.get("blockers") or [])
        await self._log("warn", f"briefing_failed: no {what}: " + "; ".join(blockers))
        await bus.publish("briefing", {"ready": False, "blockers": blockers, "symbol": symbol,
                                       "implementation": b.get("implementation"), "ts": b.get("ts"),
                                       "summary": b.get("summary", "")})
        return None

    async def _risk_and_submit(self, order: Order, price: float, raise_on_reject: bool = False,
                               briefing: Optional[dict[str, Any]] = None, trim: bool = False) -> Order:
        if briefing is not None:
            set_if_field(order, "briefing_json", json.dumps(briefing, default=str))
        if self._zero_halted or await self._zero_flag_set():
            self._zero_halted = True
            return await self._reject(order, self.halt_reason, raise_on_reject)
        portfolio = await self.portfolio()
        if portfolio.stale:
            msg = f"order {order.side} {order.qty:g} {order.symbol} skipped: broker '{self.broker.name}' could not be read"
            await self._log("warn", msg)
            order.status = "rejected"
            order.note = (order.note + " | " if order.note else "") + "broker unavailable; not submitted"
            if raise_on_reject:
                raise BrokerUnavailable(msg)
            return order
        if self.broker.name != "paper":
            ok, why = await self._live_gate()
            if not ok:
                return await self._reject(order, f"{why}; broker '{self.broker.name}' order refused", raise_on_reject)
        if trim:
            held = self.risk._current_qty(portfolio, order.symbol)
            ok, reason = (order.side == "sell" and 0 < order.qty <= held + 1e-9), "ok (trim to ceiling, R3)"
            if not ok:
                reason = f"trim refused: sell {order.qty:g} vs held {held:g}"
        else:
            ok, reason = self.risk.check(order, portfolio, price)
        if not ok:
            if self.risk.halted:
                await self._save_risk_state()
            return await self._reject(order, reason, raise_on_reject)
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
        if order.status in WORKING_STATUSES:
            self._working[order.id] = order
        else:
            self._working.pop(order.id, None)
        # R6: a paper trade never starts the practice clock; only the scheduler's gated real-day counter does
        # (first live AIS position + live, non-simulated price), so simulated or replayed trades cannot count.
        await self._save_risk_state()          # a fill moved cash/positions: persist peak + day baseline now
        await self._publish_portfolio()
        return order

    async def _live_gate(self) -> tuple[bool, str]:
        """R7: refresh the practice verdict (R6) and ask the risk manager whether real money may move."""
        try:
            self.risk.practice_verdict = str((await practice_report(self.db, self.settings, self)).get("verdict"))
        except Exception as e:  # noqa: BLE001
            log.warning("practice report unavailable: %s", e)
            self.risk.practice_verdict = "unknown"
        return self.risk.live_gate()

    async def _reject(self, order: Order, reason: str, raise_on_reject: bool) -> Order:
        order.status = "rejected"
        order.note = (order.note + " | " if order.note else "") + reason
        await self.db.upsert_order(order)
        await bus.publish("order", order)
        await self._log("warn", f"order REJECTED {order.side} {order.qty:g} {order.symbol}: {reason}")
        if raise_on_reject:
            raise OrderRejected(reason)
        return order

    # ------------------------------------------------------------------ R3 trim / R4 zero halt
    async def _maybe_trim(self, mark: float) -> None:
        """R3: sell the bot's book down to the ceiling when marks pushed gross exposure above it."""
        if self._trimming or not self._connected:
            return
        try:
            positions = await self.broker.positions()
            equity = float(await self._equity(positions))
        except BrokerError as e:
            log.debug("trim check skipped: %s", e)
            return
        if not equity > 0:
            return
        cap = self.risk.max_gross_pct * equity
        gross = gross_exposure(positions)
        if gross <= cap + 1e-6:
            return
        excess = gross - cap
        # Largest position first; whole shares, so the sale may close the position.
        for p in sorted(positions, key=lambda x: abs(x.qty) * (x.market_price or 0.0), reverse=True):
            if p.qty <= 0:
                continue
            px = float(p.market_price or (mark if p.symbol == self.instrument else 0.0))
            if px <= 0:
                continue
            qty = min(float(p.qty), float(math.ceil(excess / (px * multiplier(p.symbol)) - 1e-9)))
            if qty < 1:
                continue
            note = (f"trim: gross exposure ${gross:,.0f} > {self.risk.max_gross_pct:.0%} of equity ${equity:,.0f} "
                    f"(R3) -> sell {qty:g} {p.symbol}")
            await self._log("warn", note)
            self._trimming = True
            try:
                briefing = await self._briefing_or_block(p.symbol, f"trim sell {qty:g} {p.symbol}")
                if briefing is None:
                    return
                order = Order(id=new_order_id(), ts=utcnow(), symbol=p.symbol, side="sell", qty=qty, type="market",
                              broker=self.broker.name, account=self.ACCOUNT, note=note)
                set_if_field(order, "kind", "trim")
                await self._risk_and_submit(order, px, briefing=briefing, trim=True)
            finally:
                self._trimming = False
            return

    async def _zero_flag_set(self) -> bool:
        if getattr(self.broker, "zero_halted", False):
            return True
        try:
            return (await self.db.get_kv(ZERO_HALT_KEY) or "") == ZERO_HALT_VALUE
        except Exception as e:  # noqa: BLE001
            log.debug("zero flag unreadable: %s", e)
            return False

    async def _check_zero_halt(self) -> bool:
        """R4: enter the zero halt when the paper broker flagged it or the bot's own equity / cash fell to zero."""
        if self._zero_halted:
            return True
        reason = ""
        if getattr(self.broker, "zero_halted", False):
            reason = getattr(self.broker, "zero_halt_detail", "") or ZERO_HALT_MSG
        else:
            try:
                equity = float(await self._equity())
                cash = float(await self.broker.cash())
            except BrokerError:
                return False
            if (cash < -1e-6 or equity <= 0) and (self.broker.name != "paper"):
                reason = f"{ZERO_HALT_MSG} [bot equity {equity:,.2f}, cash {cash:,.2f}]"
                trigger = getattr(self.broker, "trigger_zero_halt", None)
                if trigger is not None:
                    await trigger(reason)
                else:
                    await self.db.set_kv(ZERO_HALT_KEY, ZERO_HALT_VALUE)
                    await bus.publish("halt", {"reason": ZERO_HALT_VALUE, "detail": reason, "ts": utcnow().isoformat()})
        if not reason and await self._zero_flag_set():
            reason = ZERO_HALT_MSG
        if not reason:
            return False
        self._zero_halted = True
        self._zero_reason = reason
        await self._log("error", f"ZERO HALT (R4): {reason}; bot stopped")
        if self.running:
            await self.stop()
        else:
            await self._publish_portfolio()
        return True

    # ------------------------------------------------------------------ working orders
    def _working_qty(self, symbol: str) -> float:
        """Signed quantity of accepted-but-unfilled orders in ``symbol`` (counted as if they will fill)."""
        return sum((1 if o.side == "buy" else -1) * float(o.qty) for o in self._working.values() if o.symbol == symbol)

    async def _refresh_working(self) -> None:
        """Ask the broker for the current status of every working order; persist and publish changes."""
        if not self._working:
            return
        fn = getattr(self.broker, "order_status", None)
        if fn is None:
            return
        for oid, order in list(self._working.items()):
            try:
                updated = await fn(oid)
            except BrokerError as e:
                log.debug("order status %s unavailable: %s", oid, e)
                continue
            if updated is None:
                continue
            if updated.status != order.status:
                await self.db.upsert_order(updated)
                await bus.publish("order", updated)
                await self._log("info", f"order {updated.id} {order.status} -> {updated.status}")
            if updated.status in WORKING_STATUSES:
                self._working[oid] = updated
            else:
                self._working.pop(oid, None)

    @property
    def working_orders(self) -> list[Order]:
        return list(self._working.values())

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
                # Transient venue outage: report the last known equity flagged ``stale`` instead of 0.0, so the
                # risk manager never books a phantom 100 % drawdown and the equity curve gets no 0 rows.
                await self._log("warn", f"portfolio read failed: {e}")
                last = self.risk.last_equity or 0.0
                return Portfolio(ts=utcnow(), cash=0.0, equity=round(float(last), 2), positions=[],
                                 daily_pnl=round(self.risk.daily_pnl(last), 2) if last else 0.0,
                                 max_drawdown=round(self.risk.drawdown(last), 4) if last else 0.0,
                                 broker=self.broker.name, bot_running=self.running, halted=self.halted,
                                 halt_reason=self.halt_reason, stale=True)
        return Portfolio(ts=utcnow(), cash=round(cash, 2), equity=round(equity, 2), positions=positions,
                         daily_pnl=round(self.risk.daily_pnl(equity), 2), max_drawdown=round(self.risk.drawdown(equity), 4),
                         broker=self.broker.name, bot_running=self.running, halted=self.halted,
                         halt_reason=self.halt_reason, account=self.ACCOUNT)

    async def practice(self) -> dict[str, Any]:
        """R6 practice report for this bot (see :func:`practice_report`)."""
        return await practice_report(self.db, self.settings, self)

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

    @staticmethod
    def _max_price_age(now: datetime) -> timedelta:
        try:
            from ..analytics.briefing_fallback import max_price_age
            return max_price_age(now)
        except Exception:  # noqa: BLE001
            return timedelta(minutes=30)

    async def _price(self, symbol: str) -> Optional[float]:
        """Latest price for ``symbol`` that is fresh enough to trade on (R5); ``None`` when stale or missing."""
        now = utcnow()
        limit = self._max_price_age(now)
        ts = self.last_price_ts.get(symbol)
        if symbol in self.last_prices and ts is not None and ts <= now + timedelta(seconds=1):
            age = now - ts
            if age <= limit:
                return self.last_prices[symbol]
            await self._log("warn", f"price for {symbol} is {age.total_seconds() / 60:.0f} min old (limit "
                                    f"{limit.total_seconds() / 60:.0f} min): not trading on it (R5)")
            return None
        # no usable cached price (none yet, or one stamped after the clock: a replay in the past must never trade
        # on today's quote) -> the last stored price at or before the clock (capped read)
        pp = await self.db.latest_price(symbol)
        if pp is None:
            return None
        ts = pp.ts if pp.ts.tzinfo else pp.ts.replace(tzinfo=timezone.utc)
        self.last_prices[symbol] = float(pp.close)
        self.last_price_ts[symbol] = ts
        await self.broker.mark(symbol, float(pp.close))
        age = now - ts
        if age > limit:
            await self._log("warn", f"stored price for {symbol} is {age.total_seconds() / 60:.0f} min old (limit "
                                    f"{limit.total_seconds() / 60:.0f} min): not trading on it (R5)")
            return None
        return float(pp.close)

    async def _prime_marks(self) -> None:
        for symbol in {self.instrument, "CL=F", "BZ=F", "USO", "BNO"}:
            pp = await self.db.latest_price(symbol)
            if pp is not None:
                self.last_prices[symbol] = float(pp.close)
                self.last_price_ts[symbol] = pp.ts if pp.ts.tzinfo else pp.ts.replace(tzinfo=timezone.utc)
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
        self._last_risk_save = utcnow()
        await self.db.set_kv(RISK_STATE_KEY, json.dumps(self.risk.state(), default=str))

    async def _maybe_save_risk_state(self, now: Optional[datetime] = None) -> None:
        """Debounced persistence of peak / start-of-day equity (a crash must not lose the peak)."""
        now = now or utcnow()
        if self._last_risk_save is None or (now - self._last_risk_save).total_seconds() >= self.RISK_SAVE_SECONDS:
            await self._save_risk_state()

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


__all__ = ["TradingBot", "get_bot", "reset_paper", "make_broker", "build_briefing", "practice_report", "set_if_field",
           "PRACTICE_STARTED_KEY", "PRACTICE_REAL_DAYS_KEY", "PRACTICE_LAST_REAL_DAY_KEY", "PRACTICE_RESETS_KEY",
           "RISK_STATE_KEY"]
