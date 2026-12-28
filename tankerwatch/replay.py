"""Replay training mode (SPEC Addendum 3): play stored history forward, blind, at a chosen speed.

A :class:`ReplaySession` owns the process-wide simulated clock (``models.set_clock_offset``) for its
lifetime. It jumps ``utcnow()`` to ``start`` and advances it at ``speed`` simulated minutes per real second
(the simulator's unit). As the clock passes each stored price bar the bar is re-published on the bus topic
``price`` exactly as the prices connector would (a :class:`~tankerwatch.models.PricePoint`), stored positions
are re-published in batches on ``position`` and stored signals on ``signal``, and a ``sim`` frame
``{event: 'replay_tick', replay_id, clock, pct, ...}`` goes out every tick. Because every ``db.py`` read is
capped at ``models.read_cap()`` (== the replay clock), nothing after the clock reaches analytics, the bot,
the briefing or the UI: the trader sees only what existed then.

Guards (founders' rules): a replay is refused while ``trading.live_enabled`` is true, while another replay
runs, and when the stored price history does not cover ``start``. Replay orders are paper-only by
construction (R1-R4 live in the risk engine); ``db.upsert_order`` / ``db.add_fill`` stamp them with the
active ``replay_id`` (:func:`current_id`) so :meth:`ReplaySession.score` can score each account against
buy-and-hold USO over the replayed window.

**Step mode** (Donald's #19, SPEC 02:25 UTC; hold points per Donald's PR #20 finding 4b): ``mode="step"``
holds the clock (``waiting``) at **end-of-day points**: the start hold is 23:59:59 UTC of the start day, and
``POST /api/sim/replay/{id}/step`` plays to 23:59:59 of the next day that has a stored bar (days without a bar
are skipped) and holds again. Daily bars are stamped at the end of their day, so a hold point shows that day's
close and an order placed at a hold fills at the next day's bar. A step is refused (409) until a ``donald``
note stamped with the *current hold clock* (exact instant, finding 6) exists. ``POST /api/sim/replay/{id}/note
{account, text}`` appends to ``replay_notes`` stamped with the replay clock (never editable); ``/score`` returns
the notes.

**Analytics at the clock** (finding 11): at every hold point (the start included) and in free mode at least once
per simulated day, the session recomputes ``analytics.fleet.compute_region_stats(db, now=clock)`` and
``analytics.signals.compute_signal(db)`` *before* ``waiting`` turns true, so the briefing (R5) is ready at the
hold instead of depending on the scheduler's real-time timers.

**Scoring** (findings 1-3): ``score()`` only uses bars with ``ts <= clock`` (benchmark, marks, equity), so a
running replay gets a "so far" score (``final: false``) and a replay stopped early is marked at the clock, never
at the planned end (``window.end`` is the plan, ``window.ended_at`` the actual). Every account starts a replay
with a fresh book at ``trading.starting_cash``; only fills and equity rows carrying this ``replay_id`` count.

**Replay end** (finding 10): every order of this replay still resting when the replay ends is cancelled
(``status 'cancelled'``, note ``replay ended``) through :func:`register_end_hook` callbacks (the paper broker
registers one) and, as a fallback, directly in the ``orders`` table.

Clock hand-over: if the simulator connector is running it is told to :meth:`release_clock` (speed 0, no
offset writes) for the duration and gets the clock back (its own persisted ``sim_time``) and its speed when
the replay ends or is stopped. Without a simulator the offset that was in force before the replay is restored.

**What a replay writes, and repeatability** (Donald, PR #20 thread, 06:47 UTC): a replay must leave the shared
history exactly as it found it, or the next replay over the same window reads this one's rows and trades
differently. Everything the replay itself *re-publishes* is stored history (bars, positions, signals) and is
never written again; what it *computes* at the hold points (``region_stats`` rows, the ``signal`` row, the
bot's orders/fills/equity snapshots) is stamped with this session's ``replay_id`` by the db layer
(``db.add_signal`` / ``add_region_stats`` / ``add_cargo`` read :func:`current_id`, like the ledger writes
already did) and is invisible to every read outside this replay (``replay_id IS NULL OR replay_id = <current>``).
Nothing is deleted at replay end: the rows stay for audit, and a new session has a new id that never matches
them, so every replay starts from a clean slate of its own. Re-published events are **marked**
(:func:`mark_replayed` / :func:`is_replayed`) so engines that would otherwise store a derived row for them do
not: the cargo engine computes and publishes an estimate for a replayed position but never stores it (its
cargo row already exists in history).
"""
from __future__ import annotations

import asyncio
import importlib
import json
import logging
import math
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Iterable, Optional

from .bus import bus as _default_bus
from .config import settings
from .models import PricePoint, clock_offset, realnow, set_clock_offset, set_read_cap_pin

log = logging.getLogger("tankerwatch.replay")

#: kv key holding the current/last replay record; each session also keeps ``sim:replay:<id>``.
KV_KEY = "sim:replay"
DEFAULT_SYMBOLS: tuple[str, ...] = ("USO", "BNO", "CL=F", "BZ=F")
MIN_SPEED, MAX_SPEED = 1.0, 600.0
#: Real seconds between clock advances (4 ticks per real second).
TICK_REAL_SECONDS = 0.25
#: SPEC Simulation screen: at most 10 position batches per real second regardless of speed.
MAX_POSITION_BATCHES_PER_SECOND = 10
POSITION_BATCH = 2000
#: Longest window a replay may cover when ``end`` is omitted.
DEFAULT_MAX_DAYS = 365
#: Speed at which a step-mode day is played (x600 = a trading day in 2.4 real seconds).
STEP_SPEED = 600.0
#: accounts whose note at the hold unlocks a step: the humans' Claudes who trade by hand (the bot never notes)
DECIDERS = ("donald", "jeffrey")

BENCHMARK_SYMBOL = "USO"
#: Accounts always present in a score (others appear when they have fills in the replay).
SCORE_ACCOUNTS: tuple[str, ...] = ("donald", "bot", "jeffrey")
#: Order statuses that count as "still resting" when a replay ends (finding 10).
RESTING_STATUSES: tuple[str, ...] = ("new", "submitted", "partial")
REPLAY_ENDED_NOTE = "replay ended"
_KEEP_SESSIONS = 20

#: Callbacks ``async fn(session)`` run when a replay ends (done, stopped or error), before the clock is handed
#: back. The paper broker registers one that cancels its resting orders with this ``replay_id`` (builder B);
#: the session also cancels them in the ``orders`` table itself, so the hook is belt and braces.
_end_hooks: list[Callable[["ReplaySession"], Awaitable[Any]]] = []


def register_end_hook(fn: Callable[["ReplaySession"], Awaitable[Any]]) -> Callable[[], None]:
    """Register ``fn(session)`` to run at replay end; returns an unregister function. Idempotent per callable."""
    if fn not in _end_hooks:
        _end_hooks.append(fn)

    def _unregister() -> None:
        try:
            _end_hooks.remove(fn)
        except ValueError:
            pass
    return _unregister


#: Side attribute set on every event the replay re-publishes from stored history (bars, positions, signals).
#: Handlers that derive and store rows from live events (the cargo engine) check :func:`is_replayed` and skip the
#: store: the derived rows of a historical event already exist in history. It is a plain instance attribute, so
#: ``model_copy`` keeps it and ``model_dump`` ignores it.
REPLAYED_ATTR = "_tw_replayed"


def mark_replayed(obj: Any) -> Any:
    """Flag ``obj`` as re-published stored history (see :data:`REPLAYED_ATTR`); returns ``obj``. Never raises."""
    try:
        object.__setattr__(obj, REPLAYED_ATTR, True)
    except Exception:  # noqa: BLE001 - slots / immutable payloads: is_replayed() falls back to the clock rule
        pass
    return obj


def is_replayed(obj: Any) -> bool:
    """True when ``obj`` is an event the replay re-published from stored history.

    The marker set by :func:`mark_replayed` decides. Without one (a payload that could not carry the
    attribute), an event stamped at or before the running replay's clock is history too: a replay plays the
    past, so anything a live connector publishes meanwhile is stamped later than the replay clock. Outside a
    replay nothing is replayed.
    """
    if getattr(obj, REPLAYED_ATTR, False):
        return True
    s = active()
    if s is None:
        return False
    ts = getattr(obj, "ts", None)
    if not isinstance(ts, datetime):
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts <= s.clock


try:  # the shared helper (finding 4a, models.py); the local copy keeps this module importable on an older tree
    from .models import end_of_day as _models_end_of_day
except ImportError:  # pragma: no cover
    _models_end_of_day = None


from contextlib import nullcontext as _nullcontext


def end_of_day(d: datetime | date) -> datetime:
    """23:59:59 UTC of the day ``d`` falls in (the hold point of a step-mode trading day; same stamp as a daily bar)."""
    if _models_end_of_day is not None:
        return _models_end_of_day(d)
    day = d.date() if isinstance(d, datetime) else d
    return datetime.combine(day, datetime.max.time(), tzinfo=timezone.utc).replace(microsecond=0)


def _parse_exact(value: Any) -> datetime:
    """ISO datetime as stored in the kv record, microseconds kept (a free-mode clock has them)."""
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    d = datetime.fromisoformat(text)
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


class ReplayError(Exception):
    """Base error; ``status`` is the HTTP code the router answers with."""
    status = 400


class ReplayRefused(ReplayError):
    """409: live trading is enabled, or another replay is running."""
    status = 409


class ReplayUncovered(ReplayError):
    """422: the stored price history does not cover the requested window."""
    status = 422

    def __init__(self, msg: str, earliest: datetime | None = None, latest: datetime | None = None) -> None:
        super().__init__(msg)
        self.earliest = earliest
        self.latest = latest


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def live_trading_enabled() -> bool:
    """``trading.live_enabled`` as configured (the ack phrase is irrelevant: the flag alone refuses a replay)."""
    return _truthy(settings.get("trading.live_enabled", False))


def parse_when(value: Any, *, end_of_day: bool = False) -> datetime:
    """``YYYY-MM-DD`` (a whole day: 00:00, or 23:59:59 with ``end_of_day``) or an ISO datetime, as UTC."""
    if isinstance(value, datetime):
        d = value
    elif isinstance(value, date):
        d = datetime.combine(value, datetime.max.time() if end_of_day else datetime.min.time())
    else:
        text = str(value).strip()
        if not text:
            raise ReplayError("empty date")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            if len(text) == 10:
                day = date.fromisoformat(text)
                d = datetime.combine(day, datetime.max.time() if end_of_day else datetime.min.time())
            else:
                d = datetime.fromisoformat(text)
        except ValueError as e:
            raise ReplayError(f"bad date {value!r}: use YYYY-MM-DD or an ISO datetime") from e
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).replace(microsecond=0)


def clamp_speed(speed: Any) -> float:
    try:
        f = float(speed)
    except (TypeError, ValueError):
        f = 60.0
    if f != f:  # NaN
        f = 60.0
    return float(min(MAX_SPEED, max(MIN_SPEED, f)))


def _pct(a: float, b: float) -> float:
    return round((b / a - 1.0) * 100.0, 4) if a else 0.0


def max_drawdown_pct(curve: Iterable[float]) -> float:
    """Largest peak-to-trough fall of ``curve`` in percent (0 for a flat or rising curve)."""
    peak = None
    worst = 0.0
    for v in curve:
        v = float(v)
        if peak is None or v > peak:
            peak = v
        elif peak > 0:
            worst = max(worst, (peak - v) / peak * 100.0)
    return round(worst, 4)


class ReplaySession:
    """One blind walk-forward replay of stored history (see module docstring).

    ``simulator`` is the running :class:`~tankerwatch.ingest.simulator.SimulatorConnector` (or ``None``);
    ``bus`` defaults to the process bus (tests pass a fake with an async ``publish(topic, data)``).
    """

    def __init__(self, db: Any, start: Any, end: Any = None, speed: Any = None,
                 symbols: Optional[Iterable[str]] = None, *, bus: Any = None, simulator: Any = None,
                 tick_real_seconds: float = TICK_REAL_SECONDS, publish_positions: bool = True,
                 publish_signals: bool = True, replay_id: str | None = None, mode: str | None = None,
                 scheduler: Any = None) -> None:
        self.db = db
        self.bus = bus or _default_bus
        self.simulator = simulator
        self.scheduler = scheduler
        self.id = replay_id or f"rp-{uuid.uuid4().hex[:12]}"
        self.start = parse_when(start)
        self.end: datetime | None = parse_when(end, end_of_day=True) if end is not None else None
        self.mode = "step" if str(mode or "").strip().lower() == "step" else "free"
        #: step mode: True while the clock holds for the trader's decision; False while a day is playing.
        self.waiting = self.mode == "step"
        self.step_target: datetime | None = None
        self.steps = 0
        self.speed = clamp_speed(STEP_SPEED if speed is None and self.mode == "step" else (60.0 if speed is None else speed))
        self.symbols = tuple(dict.fromkeys(str(s).strip().upper() for s in (symbols or DEFAULT_SYMBOLS) if str(s).strip()))
        if not self.symbols:
            self.symbols = DEFAULT_SYMBOLS
        self.tick_real_seconds = max(0.02, float(tick_real_seconds))
        self.publish_positions = publish_positions
        self.publish_signals = publish_signals
        self.status = "new"                     # new | running | stopped | done | error
        #: Step mode holds at end-of-day points (finding 4b): the start hold is 23:59:59 of the start day.
        self.clock: datetime = end_of_day(self.start) if self.mode == "step" else self.start
        #: The clock of the current (or last) hold point in step mode; ``None`` in free mode.
        self.hold_clock: datetime | None = self.clock if self.mode == "step" else None
        #: Replay clock when the session ended (done or stopped): the score is marked here, never at ``end``.
        self.ended_at: datetime | None = None
        #: Why it ended ("end of window reached", "stopped by user", "halted: zero", ...); ``None`` while running.
        self.ended_reason: str | None = None
        #: True when a rule tripped inside the replay ended it (:meth:`halt`, e.g. R4 in a replay book).
        self.halted = False
        self._last_analytics_day: date | None = None
        #: ts of the signals this session computed itself (published once, never re-published as stored history)
        self._own_signal_ts: set[datetime] = set()
        self.started_real: datetime | None = None
        self.finished_real: datetime | None = None
        self.error: str = ""
        self.bars: list[PricePoint] = []
        self.bars_published = 0
        self.positions_published = 0
        self.signals_published = 0
        self.last_close: dict[str, float] = {}
        self.earliest: datetime | None = None
        self.latest: datetime | None = None
        self._task: Optional[asyncio.Task] = None
        self._prior_offset: timedelta = timedelta(0)
        self._sim_prior_speed: float | None = None
        self._sim_released = False
        self._bar_idx = 0
        self._last_kv = 0.0

    # ------------------------------------------------------------------ preparation
    async def prepare(self) -> None:
        """Check coverage, fix ``end`` and pre-load the bars (uncapped: the driver is allowed to see them)."""
        self.earliest, self.latest = await self.db.price_span(self.symbols)
        if self.earliest is None or self.latest is None:
            raise ReplayUncovered(f"no stored price history for {', '.join(self.symbols)}; nothing to replay")
        if self.start < self.earliest.replace(hour=0, minute=0, second=0, microsecond=0):
            raise ReplayUncovered(
                f"start {self.start.date()} precedes the stored history; earliest available day is "
                f"{self.earliest.date().isoformat()}", self.earliest, self.latest)
        if self.end is None:
            self.end = min(self.latest, self.start + timedelta(days=DEFAULT_MAX_DAYS))
            if self.end <= self.start:
                self.end = self.start + timedelta(days=1)
        if self.end <= self.start:
            raise ReplayError(f"end {self.end.isoformat()} must be after start {self.start.isoformat()}")
        if self.mode == "step" and self.end < self.clock:
            # the start hold is the end of the start day; a shorter window has nothing to step through
            self.clock = self.end
            self.hold_clock = self.end
        self.bars = await self.db.price_bars_between(self.symbols, self.start, self.end, uncapped=True)
        if not self.bars:
            raise ReplayUncovered(
                f"no stored bars for {', '.join(self.symbols)} between {self.start.date()} and {self.end.date()}; "
                f"history covers {self.earliest.date()} .. {self.latest.date()}", self.earliest, self.latest)
        self.bars.sort(key=lambda b: (b.ts, b.symbol))

    # ------------------------------------------------------------------ lifecycle
    async def start_session(self) -> "ReplaySession":
        """Validate, take the clock, write the kv record and start the driver task."""
        if live_trading_enabled():
            raise ReplayRefused("replay refused: trading.live_enabled is true (replay is paper-only, by rule)")
        if self.status == "running":
            return self
        await self.prepare()
        # prepare() yielded to the event loop (DB reads): another session may have taken the clock meanwhile.
        # One clock, one session: a second running replay would re-assert its own clock every tick and a trader
        # in the first would read the other replay's (later) data (founders audit BR-1).
        other = active()
        if other is not None and other is not self:
            raise ReplayRefused(f"replay {other.id} is already running; stop it first")
        self._prior_offset = clock_offset()
        sim = self.simulator
        if sim is not None:
            try:
                self._sim_prior_speed = float(getattr(sim, "speed_factor", 60.0))
                release = getattr(sim, "release_clock", None)
                if release is not None:
                    release()
                else:  # older simulator without clock ownership: pausing is the best we can do
                    setattr(sim, "speed_factor", 0.0)
                self._sim_released = True
            except Exception as e:  # noqa: BLE001
                log.warning("replay: could not pause the simulator: %s", e)
        self.clock = end_of_day(self.start) if self.mode == "step" else self.start
        if self.mode == "step" and self.end is not None and self.end < self.clock:
            self.clock = self.end
        # Donald's finding 16: live rows still in flight (buffered cargo estimates, a region/signal/equity job
        # mid-write) must land in history as history. The scheduler flushes the cargo engine and holds its
        # analytics jobs off while we take the clock and register; without a scheduler we take it at once.
        takeover = getattr(self.scheduler, "replay_takeover", None)
        async with (takeover() if takeover is not None else _nullcontext()):
            set_clock_offset(self.clock - realnow())
            self.status = "running"
            self.started_real = realnow()
            # This session owns the clock from here on: ``current_id()`` must name it BEFORE anything is published
            # (the start-hold signal below makes the bot trade; the paper broker, db.py and prices.py all key the
            # book, the marks and the ledger rows on ``current_id()``). Registering it after the start-hold work
            # let the bot sell the PRACTICE book at the replay's price (verifier, PR #20 finding 3).
            _register_active(self)
        if self.mode == "step":
            # finding 11: the start is a hold point; the fleet totals and the score must be as-of the clock
            # before the trader is told the clock holds (waiting is true in the very first status).
            self.hold_clock = self.clock
            self.waiting = False
            set_read_cap_pin(self.clock)       # the hold is exact: nothing stamped after 23:59:59 is readable (finding 8)
            await self._recompute_analytics("start hold")
            self.waiting = True
        await self._write_kv()
        log.warning("replay %s started: %s -> %s at x%g (%d bars, %s)", self.id, self.start.isoformat(),
                    self.end.isoformat() if self.end else "?", self.speed, len(self.bars), ", ".join(self.symbols))
        await self._publish_sim("replay_started")
        self._task = asyncio.create_task(self._run(), name=f"replay:{self.id}")
        return self

    async def stop(self, reason: str = "stopped") -> dict[str, Any]:
        """Stop the driver (if running) and hand the clock back. Idempotent."""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self.status == "running":
            await self._finish("stopped", reason)
        return self.status_dict()

    async def halt(self, reason: str = "zero") -> dict[str, Any]:
        """Stop the replay because a rule tripped inside it (the paper broker's R4 zero halt in a replay book).

        Same end as :meth:`stop` (status ``stopped``, resting orders cancelled, clock handed back) but the record
        says why: ``halted: true`` and ``ended_reason: "halted: <reason>"`` in the status and the score. The status
        value itself stays ``stopped`` (the Replay tab knows ``running | done | stopped``).
        """
        self.halted = True
        return await self.stop(f"halted: {reason}")

    async def wait(self, timeout: float | None = None) -> None:
        """Wait for the driver task to end (tests)."""
        if self._task is not None:
            await asyncio.wait_for(asyncio.shield(self._task), timeout=timeout)

    @property
    def running(self) -> bool:
        return self.status == "running"

    # ------------------------------------------------------------------ driver
    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        last = loop.time()
        prev_clock = self.clock
        try:
            # bars stamped exactly at ``start`` belong to the first tick (in step mode: the whole start day)
            await self._publish_due(self.start - timedelta(microseconds=1))
            if self.mode == "step":
                await self._publish_sim("replay_waiting")
            else:
                await self._daily_analytics()            # finding 11: free mode, at least once per simulated day
            while True:
                await asyncio.sleep(self.tick_real_seconds)
                now = loop.time()
                real_dt = max(0.0, now - last)
                last = now
                assert self.end is not None
                if self.mode == "step" and self.waiting:
                    # the clock holds for the trader's decision: nothing moves, nothing is published
                    set_clock_offset(self.clock - realnow())
                    if time.monotonic() - self._last_kv >= 2.0:
                        await self._write_kv()
                    continue
                prev_clock = self.clock
                limit = self.end if self.step_target is None else min(self.end, self.step_target)
                self.clock = min(limit, self.clock + timedelta(seconds=self.speed * 60.0 * real_dt))
                set_clock_offset(self.clock - realnow())
                await self._publish_due(prev_clock)
                await self._publish_sim("replay_tick")
                if time.monotonic() - self._last_kv >= 2.0:
                    await self._write_kv()
                if self.mode != "step":
                    await self._daily_analytics()
                if self.clock >= self.end:
                    await self._finish("done", "end of window reached")
                    return
                if self.step_target is not None and self.clock >= self.step_target:
                    # a hold point: analytics as-of the clock first, then the clock holds (finding 11)
                    self.step_target = None
                    self.hold_clock = self.clock
                    set_read_cap_pin(self.clock)   # exact hold (finding 8): the offset clock drifts by ms between ticks
                    await self._recompute_analytics("hold")
                    self.waiting = True
                    await self._write_kv()
                    await self._publish_sim("replay_waiting")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("replay %s crashed", self.id)
            self.error = f"{type(e).__name__}: {e}"
            await self._finish("error", self.error)

    async def _publish_due(self, prev_clock: datetime) -> None:
        """Bars with ``ts <= clock`` not yet sent (in order), then positions/signals in ``(prev, clock]``."""
        n = len(self.bars)
        while self._bar_idx < n and self.bars[self._bar_idx].ts <= self.clock:
            bar = self.bars[self._bar_idx]
            self._bar_idx += 1
            self.last_close[bar.symbol] = float(bar.close)
            # stored history going out again: marked so no engine stores a derived row for it (Donald, 06:47 UTC)
            await self.bus.publish("price", mark_replayed(bar))
            self.bars_published += 1
        if self.publish_positions and self.clock > prev_clock:
            await self._publish_positions(prev_clock)
        if self.publish_signals and self.clock > prev_clock:
            await self._publish_signals(prev_clock)

    async def _publish_positions(self, prev_clock: datetime) -> None:
        reader = getattr(self.db, "positions_between", None)
        if reader is None:
            return
        try:
            rows = await reader(prev_clock + timedelta(microseconds=1), self.clock + timedelta(microseconds=1))
        except Exception as e:  # noqa: BLE001
            log.debug("replay: positions read failed: %s", e)
            return
        if not rows:
            return
        max_batches = max(1, int(MAX_POSITION_BATCHES_PER_SECOND * self.tick_real_seconds))
        size = max(POSITION_BATCH, math.ceil(len(rows) / max_batches))
        for i in range(0, len(rows), size):
            batch = rows[i:i + size]
            for p in batch:
                # a historical position: its cargo row is already in history, the cargo engine must not store another
                await self.bus.publish("position", mark_replayed(p))
            self.positions_published += len(batch)

    async def _publish_signals(self, prev_clock: datetime) -> None:
        reader = getattr(self.db, "signals", None)
        if reader is None:
            return
        try:
            sigs = await reader(limit=50)          # capped at the clock by db.py
        except Exception as e:  # noqa: BLE001
            log.debug("replay: signals read failed: %s", e)
            return
        for s in sigs:
            if prev_clock < s.ts <= self.clock and s.ts not in self._own_signal_ts:
                await self.bus.publish("signal", mark_replayed(s))
                self.signals_published += 1

    # ------------------------------------------------------------------ analytics at the clock (finding 11)
    async def _daily_analytics(self) -> None:
        """Free mode: recompute once per simulated day (the first time at the start)."""
        day = self.clock.date()
        if self._last_analytics_day == day:
            return
        self._last_analytics_day = day
        await self._recompute_analytics(f"day {day.isoformat()}")

    async def _recompute_analytics(self, why: str) -> dict[str, Any]:
        """Fleet totals then the composite score, both as-of the replay clock; published on the bus.

        ``analytics.fleet.compute_region_stats(db, now=clock)`` stamps its rows with the clock and reads
        positions through the capped ``db`` reads; ``analytics.signals.compute_signal(db)`` reads the capped
        region statistics and closes and stamps the signal ``utcnow()`` (== the clock while the replay owns it).
        Never raises: a failing analytics module is logged and the replay goes on (the briefing will say why).
        """
        out: dict[str, Any] = {"region_stats": 0, "signal": None}
        self._last_analytics_day = self.clock.date()
        set_clock_offset(self.clock - realnow())
        try:
            fleet = importlib.import_module("tankerwatch.analytics.fleet")
            rows = await fleet.compute_region_stats(self.db, now=self.clock)
            rows = list(rows or [])
            out["region_stats"] = len(rows)
            if rows:
                await self.bus.publish("region_stats", rows)
        except ModuleNotFoundError as e:
            log.debug("replay %s: region stats skipped (%s)", self.id, e)
        except Exception as e:  # noqa: BLE001
            log.warning("replay %s: region stats at %s failed: %s: %s", self.id, self.clock.isoformat(), type(e).__name__, e)
        try:
            signals = importlib.import_module("tankerwatch.analytics.signals")
            try:
                # stamped exactly at the hold clock (never a few ms ahead of it, which the capped reads would hide)
                sig = await signals.compute_signal(self.db, now=self.clock)
            except TypeError:                                # older signals.py without ``now``: utcnow() == clock
                set_clock_offset(self.clock - realnow())
                sig = await signals.compute_signal(self.db)  # stores + publishes 'signal' on the process bus
            out["signal"] = sig
            if sig is not None:
                self._own_signal_ts.add(sig.ts)
                self.signals_published += 1
                if self.bus is not _default_bus:
                    await self.bus.publish("signal", sig)
        except ModuleNotFoundError as e:
            log.debug("replay %s: signal skipped (%s)", self.id, e)
        except Exception as e:  # noqa: BLE001
            log.warning("replay %s: signal at %s failed: %s: %s", self.id, self.clock.isoformat(), type(e).__name__, e)
        log.info("replay %s: analytics at %s (%s): %d region rows, signal %s", self.id, self.clock.isoformat(), why,
                 out["region_stats"], "ok" if out["signal"] is not None else "none")
        return out

    # ------------------------------------------------------------------ replay end (finding 10)
    async def _cancel_resting_orders(self) -> int:
        """Cancel every order of this replay still resting: the broker's hooks first, then the ``orders`` table."""
        for hook in list(_end_hooks):
            try:
                await hook(self)
            except Exception as e:  # noqa: BLE001
                log.warning("replay %s: end hook %s failed: %s", self.id, getattr(hook, "__name__", hook), e)
        reader = getattr(self.db, "orders", None)
        writer = getattr(self.db, "upsert_order", None)
        if reader is None or writer is None:
            return 0
        try:
            rows = await reader(limit=100_000, account=None, replay_id=self.id)
        except TypeError:
            rows = [o for o in await reader(limit=100_000, account=None) if getattr(o, "replay_id", None) == self.id]
        except Exception as e:  # noqa: BLE001
            log.warning("replay %s: could not read resting orders: %s", self.id, e)
            return 0
        n = 0
        for o in rows:
            if getattr(o, "status", None) not in RESTING_STATUSES:
                continue
            try:
                o.status = "cancelled"
                o.note = (o.note + " | " if o.note else "") + REPLAY_ENDED_NOTE
                await writer(o)
                await self.bus.publish("order", o)
                n += 1
            except Exception as e:  # noqa: BLE001
                log.warning("replay %s: could not cancel order %s: %s", self.id, getattr(o, "id", "?"), e)
        if n:
            log.warning("replay %s: cancelled %d resting order(s) (replay ended)", self.id, n)
        return n

    async def _finish(self, status: str, reason: str) -> None:
        if self.status != "running":
            return
        self.status = status
        self.ended_at = self.clock
        self.ended_reason = reason
        self.finished_real = realnow()
        self.waiting = False
        self.step_target = None
        try:
            await self._cancel_resting_orders()
        except Exception as e:  # noqa: BLE001
            log.warning("replay %s: cancelling resting orders failed: %s", self.id, e)
        self._restore_clock()
        await self._write_kv()
        log.warning("replay %s %s (%s): clock %s, %d/%d bars, %d positions, %d signals", self.id, status, reason,
                    self.clock.isoformat(), self.bars_published, len(self.bars), self.positions_published,
                    self.signals_published)
        await self._publish_sim("replay_done" if status == "done" else f"replay_{status}", reason=reason)
        _retire(self)

    def _restore_clock(self) -> None:
        """Give the clock back: the simulator's own time (and speed) if it runs, else the prior offset."""
        set_read_cap_pin(None)
        sim = self.simulator
        restored = False
        if sim is not None and self._sim_released:
            try:
                reclaim = getattr(sim, "reclaim_clock", None)
                if reclaim is not None:
                    reclaim(resume=False)
                    restored = bool(getattr(sim, "_task", None) is not None and not sim._task.done())
                if self._sim_prior_speed is not None:
                    setter = getattr(sim, "set_speed", None)
                    if setter is not None:
                        setter(self._sim_prior_speed)
                    else:
                        setattr(sim, "speed_factor", self._sim_prior_speed)
            except Exception as e:  # noqa: BLE001
                log.warning("replay: simulator restore failed: %s", e)
            self._sim_released = False
        if not restored:
            set_clock_offset(self._prior_offset)

    # ------------------------------------------------------------------ step mode + notes
    def current_day(self) -> date:
        """The trading day the clock is in (UTC date of the replay clock)."""
        return self.clock.date()

    def next_day_end(self) -> datetime:
        """Hold point of the next trading day: 23:59:59 of the first day after the clock that has a stored bar
        (days without a bar are skipped); ``end`` when there is none."""
        assert self.end is not None
        for b in self.bars[self._bar_idx:]:
            if b.ts > self.clock:
                return min(self.end, end_of_day(b.ts))
        return self.end

    async def notes(self) -> list[dict[str, Any]]:
        reader = getattr(self.db, "replay_notes", None)
        if reader is None:
            return []
        try:
            rows = await reader(self.id)
        except Exception as e:  # noqa: BLE001
            log.debug("replay: notes read failed: %s", e)
            return []
        return [{"ts": r.get("ts"), "account": r.get("account"), "text": r.get("text")} for r in rows]

    async def has_note_at_hold(self, account: str = "donald") -> bool:
        """True when ``account`` wrote a note stamped with the CURRENT hold clock (exact instant, finding 6).

        Notes are stamped with the replay clock, which does not move while the clock holds, so a note written
        at this hold carries exactly ``self.clock``. Matching on the date would count a note twice when two
        holds share a date (Donald's #6)."""
        at = self.clock.replace(microsecond=0)
        for n in await self.notes():
            if n.get("account") != account:
                continue
            try:
                if parse_when(n.get("ts")) == at:
                    return True
            except ReplayError:
                continue
        return False

    async def has_note_today(self, account: str = "donald") -> bool:
        """Old name of :meth:`has_note_at_hold` (kept for callers; same exact-instant rule)."""
        return await self.has_note_at_hold(account)

    async def note(self, account: str, text: str) -> dict[str, Any]:
        """Append a decision note stamped with the REPLAY clock. Refused when the replay is not running."""
        if not self.running:
            raise ReplayRefused(f"replay {self.id} is not running; notes can only be written during the replay")
        acct = str(account or "").strip().lower() or "donald"
        body = str(text or "").strip()
        if not body:
            e = ReplayError("note text is empty")
            e.status = 422
            raise e
        adder = getattr(self.db, "add_replay_note", None)
        if adder is None:
            raise ReplayError("this database cannot store replay notes")
        rec = await adder(self.id, self.clock, acct, body)
        await self._publish_sim("replay_note", account=acct, note_ts=rec["ts"])
        return {"replay_id": self.id, "ts": rec["ts"], "account": acct, "text": body, "clock": self.clock.isoformat()}

    async def step(self) -> dict[str, Any]:
        """Step mode: play exactly one trading day, then hold again. 409 unless waiting with a note at this hold from
        one of :data:`DECIDERS` (Jeffrey's rehearsal 1: the lock accepted only Donald, so Jeffrey had to mirror)."""
        if not self.running:
            raise ReplayRefused(f"replay {self.id} is not running")
        if self.mode != "step":
            raise ReplayRefused("this replay runs freely at x%g; only a step-mode replay has days to step" % self.speed)
        if not self.waiting:
            raise ReplayRefused("the day is still playing; wait for the clock to hold")
        if not any([await self.has_note_at_hold(a) for a in DECIDERS]):
            raise ReplayRefused(f"no decision note from {' or '.join(DECIDERS)} for {self.current_day().isoformat()} "
                                f"(hold clock {self.clock.isoformat()}) yet; write the decision down before the clock moves")
        self.step_target = self.next_day_end()
        self.waiting = False
        set_read_cap_pin(None)                 # the clock moves again
        self.steps += 1
        await self._write_kv()
        await self._publish_sim("replay_step", step_target=self.step_target.isoformat())
        return self.status_dict()

    # ------------------------------------------------------------------ status / persistence
    @property
    def pct(self) -> float:
        if self.end is None or self.end <= self.start:
            return 0.0
        return round(min(100.0, max(0.0, (self.clock - self.start) / (self.end - self.start) * 100.0)), 2)

    @property
    def final(self) -> bool:
        """True once the replay is over (done, stopped or error): the score will not change any more."""
        return self.status in ("done", "stopped", "error")

    def status_dict(self) -> dict[str, Any]:
        return {
            "replay_id": self.id, "status": self.status, "running": self.running, "final": self.final,
            "start": self.start.isoformat(), "end": self.end.isoformat() if self.end else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "ended_reason": self.ended_reason, "halted": bool(self.halted),
            "speed": self.speed, "clock": self.clock.isoformat(), "pct": self.pct,
            "mode": self.mode, "waiting": bool(self.mode == "step" and self.running and self.waiting),
            "hold_clock": self.hold_clock.isoformat() if self.hold_clock else None,
            "step_target": self.step_target.isoformat() if self.step_target else None, "steps": self.steps,
            "day": self.current_day().isoformat(),
            "symbols": list(self.symbols), "bars_total": len(self.bars), "bars_published": self.bars_published,
            "positions_published": self.positions_published, "signals_published": self.signals_published,
            "started_real": self.started_real.isoformat() if self.started_real else None,
            "finished_real": self.finished_real.isoformat() if self.finished_real else None,
            "error": self.error or None,
            # ``history.latest`` is the newest stored bar, i.e. the present: hidden while the replay runs so the
            # status never tells the trader how far the history (their future) extends (BR-6).
            "history": {"earliest": self.earliest.isoformat() if self.earliest else None,
                        "latest": self.latest.isoformat() if self.latest and not self.running else None},
        }

    async def _write_kv(self) -> None:
        self._last_kv = time.monotonic()
        setter = getattr(self.db, "set_kv", None)
        if setter is None:
            return
        rec = json.dumps(self.status_dict(), default=str)
        try:
            await setter(KV_KEY, rec)
            await setter(f"{KV_KEY}:{self.id}", rec)
        except Exception as e:  # noqa: BLE001
            log.debug("replay: kv write failed: %s", e)

    async def _publish_sim(self, event: str, **extra: Any) -> None:
        frame = {"event": event, "replay_id": self.id, "clock": self.clock.isoformat(), "pct": self.pct,
                 "speed": self.speed, "start": self.start.isoformat(), "end": self.end.isoformat() if self.end else None,
                 "status": self.status, "bars_published": self.bars_published, **extra}
        try:
            await self.bus.publish("sim", frame)
        except Exception as e:  # noqa: BLE001
            log.debug("replay: sim publish failed: %s", e)

    # ------------------------------------------------------------------ scoring
    async def score(self) -> dict[str, Any]:
        """Per-account result over the replayed window vs buy-and-hold USO.

        Accounts: fills carrying this ``replay_id`` (cash flow incl. commissions) applied to the equity the
        account had at the window start (its last equity row before ``start``, else ``trading.starting_cash``);
        open positions are marked at the last replayed close. Drawdown uses the stored equity rows inside the
        window plus the start/end points. Benchmark: ``starting_cash`` into whole USO shares at the first USO
        close AFTER the start hold (the first fill a trader could get), held to the last one.
        """
        start_cash = float(settings.get("trading.starting_cash", 100_000.0) or 100_000.0)
        assert self.end is not None
        # Findings 1 + 2: only what the trader could have seen counts. ``as_of`` is the replay clock: while
        # running, the score is "so far"; after a stop it is the stop clock, never the planned end.
        as_of = self.ended_at if (self.final and self.ended_at is not None) else self.clock
        all_bars = self.bars or await self.db.price_bars_between(self.symbols, self.start, self.end, uncapped=True)
        bars = [b for b in all_bars if b.ts <= as_of]
        closes: dict[str, list[tuple[datetime, float]]] = {}
        for b in sorted(bars, key=lambda b: (b.ts, b.symbol)):
            closes.setdefault(b.symbol, []).append((b.ts, float(b.close)))
        last_close = {sym: pts[-1][1] for sym, pts in closes.items() if pts}

        accounts = list(SCORE_ACCOUNTS)
        for f in await self._replay_fills(None):
            if f.account and f.account not in accounts:
                accounts.append(f.account)
        out_accounts: dict[str, Any] = {}
        for acct in accounts:
            out_accounts[acct] = await self._score_account(acct, start_cash, last_close, as_of)

        bench: dict[str, Any] = {"symbol": BENCHMARK_SYMBOL, "return_pct": 0.0, "max_drawdown_pct": 0.0, "shares": 0,
                                 "start_equity": start_cash, "end_equity": start_cash, "first_close": None,
                                 "last_close": None, "bars": 0}
        # Donald's (13), fairness: a trader's first order fills at the first bar after the start hold, so buy-and-hold
        # buys there too, never at the start close the trader was only shown.
        entry_after = end_of_day(self.start) if self.mode == "step" else self.start
        series = [(ts, c) for ts, c in (closes.get(BENCHMARK_SYMBOL) or []) if ts > entry_after]
        bench["entry_after"] = entry_after.isoformat()
        if series:
            first = series[0][1]
            shares = int(start_cash // first) if first > 0 else 0
            leftover = start_cash - shares * first
            curve = [leftover + shares * c for _, c in series]
            bench.update({"shares": shares, "first_close": first, "last_close": series[-1][1], "bars": len(series),
                          "end_equity": round(curve[-1], 2), "return_pct": _pct(start_cash, curve[-1]),
                          "max_drawdown_pct": max_drawdown_pct(curve)})

        def _beat(name: str) -> str:
            a = out_accounts.get(name) or {}
            if not a.get("n_trades"):
                return f"{name}: no trades"
            diff = round(float(a.get("return_pct", 0.0)) - float(bench["return_pct"]), 2)
            return f"{name}: {'beat' if diff > 0 else 'did not beat'} buy-and-hold USO by {diff:+.2f} pts"
        verdict = "; ".join(_beat(n) for n in ("donald", "bot"))
        if not self.final:
            verdict += " (so far, to " + as_of.isoformat() + ")"
        return {"replay_id": self.id, "status": self.status, "mode": self.mode, "final": self.final,
                "ended_at": self.ended_at.isoformat() if self.ended_at else None,
                "ended_reason": self.ended_reason, "halted": bool(self.halted),
                "hold_clock": self.hold_clock.isoformat() if self.hold_clock else None,
                "window": {"start": self.start.isoformat(), "end": self.end.isoformat(),
                           "ended_at": self.ended_at.isoformat() if self.ended_at else None,
                           "clock": self.clock.isoformat(), "as_of": as_of.isoformat(),
                           "bars": len(bars), "bars_total": len(all_bars), "symbols": list(self.symbols)},
                "accounts": out_accounts, "benchmark_uso": bench, "verdict": verdict,
                "notes": await self.notes(),
                # SPEC's short keys, so both shapes work for the Simulation screen
                "donald": out_accounts.get("donald"), "bot": out_accounts.get("bot")}

    async def _replay_fills(self, acct: str | None) -> list[Any]:
        """Fills of this replay only (``db.fills(replay_id=...)``, builder B's filter; else filtered here)."""
        try:
            fills = await self.db.fills(limit=1_000_000, account=acct, replay_id=self.id)
        except TypeError:
            fills = [f for f in await self.db.fills(limit=1_000_000, account=acct)
                     if getattr(f, "replay_id", None) == self.id]
        return [f for f in fills if getattr(f, "replay_id", None) in (None, self.id)]

    async def _replay_equity_rows(self, acct: str, as_of: datetime) -> list[dict[str, Any]]:
        """Equity rows of ``acct`` written during this replay with ``ts <= as_of`` (finding 8: never the present).

        Prefers ``db.equity_between(start, as_of, acct, replay_id=...)`` / ``db.equity_curve(replay_id=...)``
        (builder B); without the filter, rows carrying another ``replay_id`` (or none, i.e. the practice book)
        are dropped when the column is there, else the time window alone bounds them.
        """
        rows: list[dict[str, Any]] = []
        between = getattr(self.db, "equity_between", None)
        curve = getattr(self.db, "equity_curve", None)
        filtered = False
        try:
            if between is not None:
                try:
                    rows = await between(self.start, as_of, acct, replay_id=self.id)
                    filtered = True
                except TypeError:
                    rows = await between(self.start, as_of, acct)
            elif curve is not None:
                try:
                    rows = await curve(limit=100_000, account=acct, replay_id=self.id)
                    filtered = True
                except TypeError:
                    rows = await curve(limit=100_000, account=acct)
        except Exception as e:  # noqa: BLE001
            log.debug("replay %s: equity rows unavailable for %s: %s", self.id, acct, e)
            rows = []
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                ts = parse_when(r["ts"])
            except (KeyError, ReplayError):
                continue
            if ts < self.start or ts > as_of:
                continue
            if not filtered and "replay_id" in r and r.get("replay_id") != self.id:
                continue
            out.append(r)
        return out

    async def _score_account(self, acct: str, start_cash: float, last_close: dict[str, float],
                             as_of: datetime | None = None) -> dict[str, Any]:
        assert self.end is not None
        as_of = as_of or self.clock
        fills = [f for f in await self._replay_fills(acct) if f.ts <= as_of + timedelta(seconds=1)]
        rows = await self._replay_equity_rows(acct, as_of)
        # Finding 3: every account trades a fresh replay book opened at starting_cash; no carry-over from
        # the practice book or from an earlier replay, so the start equity is always starting_cash.
        start_equity = start_cash
        cash = float(start_equity)
        pos: dict[str, float] = {}
        cost: dict[str, float] = {}      # average cost per unit per symbol (hit rate on round trips)
        wins = losses = 0
        buys = sells = 0
        for f in fills:
            qty, px, comm = float(f.qty), float(f.price), float(f.commission or 0.0)
            held = pos.get(f.symbol, 0.0)
            if f.side == "buy":
                cash -= qty * px + comm
                cost[f.symbol] = ((cost.get(f.symbol, 0.0) * held) + qty * px) / (held + qty) if held + qty > 0 else px
                pos[f.symbol] = held + qty
                buys += 1
            else:
                cash += qty * px - comm
                pos[f.symbol] = held - qty
                sells += 1
                if held > 0:
                    pnl = (px - cost.get(f.symbol, px)) * min(qty, held) - comm
                    if pnl > 0:
                        wins += 1
                    else:
                        losses += 1
                if pos[f.symbol] <= 1e-9:
                    pos.pop(f.symbol, None)
                    cost.pop(f.symbol, None)
        marked = 0.0
        for sym, q in pos.items():
            px = last_close.get(sym)
            if px is None:
                px = next((float(f.price) for f in reversed(fills) if f.symbol == sym), 0.0)
            marked += q * px
        end_equity = cash + marked
        curve = [float(start_equity)] + [float(r["equity"]) for r in rows] + [end_equity]
        round_trips = wins + losses
        return {"start_equity": round(float(start_equity), 2), "end_equity": round(end_equity, 2),
                "return_pct": _pct(float(start_equity), end_equity), "max_drawdown_pct": max_drawdown_pct(curve),
                "n_trades": len(fills), "buys": buys, "sells": sells, "round_trips": round_trips,
                "hit_rate": round(wins / round_trips, 4) if round_trips else None,
                "cash": round(cash, 2), "open_positions": {k: v for k, v in pos.items()},
                "equity_points": len(rows)}


# ---------------------------------------------------------------------- module-level registry
_active: Optional[ReplaySession] = None
_sessions: dict[str, ReplaySession] = {}
#: The session :func:`start_replay` is starting right now (set before its first ``await``, cleared when it is
#: registered or fails), so concurrent starts are refused while the first one is still preparing (BR-1).
_starting: Optional[ReplaySession] = None


def current_id() -> str | None:
    """Id of the replay that owns the clock right now, else ``None`` (read by db.py, prices.py, builder A)."""
    s = _active
    return s.id if s is not None and s.status == "running" else None


def active() -> Optional[ReplaySession]:
    """The running session, or ``None``."""
    s = _active
    return s if s is not None and s.status == "running" else None


def get(replay_id: str) -> Optional[ReplaySession]:
    return _sessions.get(replay_id)


def last() -> Optional[ReplaySession]:
    """The running session, else the most recently started one this process knows about."""
    if active() is not None:
        return _active
    return max(_sessions.values(), key=lambda s: s.started_real or datetime.min.replace(tzinfo=timezone.utc),
               default=None)


def running_sessions() -> list[ReplaySession]:
    """Every session this process knows about whose status is ``running`` (normally at most one)."""
    out = [s for s in _sessions.values() if s.status == "running"]
    if _active is not None and _active.status == "running" and _active not in out:
        out.append(_active)
    return out


def _retire(session: ReplaySession) -> None:
    global _active
    if _active is session:
        _active = None


def _register_active(session: ReplaySession) -> None:
    """Make ``session`` the one :func:`current_id` / :func:`active` answer for (called by ``start_session`` the
    moment the session takes the clock, before its first publish)."""
    global _active
    _active = session
    _sessions[session.id] = session


async def start_replay(db: Any, start: Any, end: Any = None, speed: Any = None,
                       symbols: Optional[Iterable[str]] = None, *, simulator: Any = None, bus: Any = None,
                       **kwargs: Any) -> ReplaySession:
    """Create and start a session after the guards (409 live / 409 busy / 422 uncovered)."""
    global _active, _starting
    if live_trading_enabled():
        raise ReplayRefused("replay refused: trading.live_enabled is true (replay is paper-only, by rule)")
    busy = active() or _starting
    if busy is not None:
        raise ReplayRefused(f"replay {busy.id} is already running; stop it first")
    # The guard above and this assignment run with no ``await`` between them, so on the single event loop a
    # second POST /api/sim/replay arriving while this one prepares (DB reads) is refused instead of starting a
    # second clock owner (founders audit BR-1).
    session = ReplaySession(db, start, end, speed, symbols, bus=bus, simulator=simulator, **kwargs)
    _starting = session
    try:
        await session.start_session()          # registers itself as active before its first publish
        _register_active(session)
    finally:
        if _starting is session:
            _starting = None
    if len(_sessions) > _KEEP_SESSIONS:
        for sid in sorted(_sessions, key=lambda k: _sessions[k].started_real or datetime.min.replace(tzinfo=timezone.utc))[:-_KEEP_SESSIONS]:
            if _sessions[sid] is not _active:
                _sessions.pop(sid, None)
    return session


async def stop_active(reason: str = "stopped") -> bool:
    """Stop every running session (normally one); returns True when at least one was stopped.

    A session that is running but not ``_active`` must never survive a stop: it would keep re-asserting its
    clock with nothing able to reach it (BR-1)."""
    stopped = False
    for s in running_sessions():
        await s.stop(reason)
        stopped = True
    return stopped


async def load_from_kv(db: Any, replay_id: str, *, bus: Any = None) -> Optional[ReplaySession]:
    """Rebuild a *finished* session from its kv record (``sim:replay:<id>``) so its score survives a restart."""
    getter = getattr(db, "get_kv", None)
    if getter is None:
        return None
    raw = await getter(f"{KV_KEY}:{replay_id}")
    if not raw:
        return None
    try:
        rec = json.loads(raw)
        s = ReplaySession(db, rec["start"], rec.get("end"), rec.get("speed", 60.0), rec.get("symbols"),
                          bus=bus, replay_id=rec.get("replay_id") or replay_id, mode=rec.get("mode"))
        s.status = "stopped" if rec.get("status") == "running" else str(rec.get("status", "done"))
        s.waiting = False
        s.steps = int(rec.get("steps", 0) or 0)
        if rec.get("clock"):
            s.clock = _parse_exact(rec["clock"])
        # a record left 'running' by a crash/restart ended where its clock last was (finding 2)
        s.ended_at = _parse_exact(rec["ended_at"]) if rec.get("ended_at") else s.clock
        s.ended_reason = rec.get("ended_reason") or ("interrupted (process restart)" if rec.get("status") == "running" else None)
        s.halted = bool(rec.get("halted", False))
        s.hold_clock = _parse_exact(rec["hold_clock"]) if rec.get("hold_clock") else (s.clock if s.mode == "step" else None)
        s.bars_published = int(rec.get("bars_published", 0) or 0)
        s.started_real = parse_when(rec["started_real"]) if rec.get("started_real") else None
        s.finished_real = parse_when(rec["finished_real"]) if rec.get("finished_real") else None
        _sessions.setdefault(s.id, s)
        return s
    except Exception as e:  # noqa: BLE001
        log.debug("replay: could not load %s from kv: %s", replay_id, e)
        return None


__all__ = ["ReplaySession", "ReplayError", "ReplayRefused", "ReplayUncovered", "start_replay", "stop_active",
           "running_sessions", "current_id", "active", "get", "last", "load_from_kv", "parse_when", "clamp_speed", "max_drawdown_pct",
           "register_end_hook", "mark_replayed", "is_replayed", "end_of_day", "DEFAULT_SYMBOLS", "KV_KEY",
           "MIN_SPEED", "MAX_SPEED", "STEP_SPEED", "RESTING_STATUSES", "REPLAY_ENDED_NOTE", "REPLAYED_ATTR"]
