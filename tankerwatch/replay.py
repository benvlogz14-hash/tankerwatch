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

**Step mode** (Donald's #19, SPEC 02:25 UTC): ``mode="step"`` holds the clock (``waiting``) until
``POST /api/sim/replay/{id}/step``, which plays exactly one trading day (to the end of the next day that has a
stored bar) and holds again; a step is refused (409) while the current day has no ``donald`` note.
``POST /api/sim/replay/{id}/note {account, text}`` appends to ``replay_notes`` stamped with the replay clock
(never editable); ``/score`` returns the notes.

Clock hand-over: if the simulator connector is running it is told to :meth:`release_clock` (speed 0, no
offset writes) for the duration and gets the clock back (its own persisted ``sim_time``) and its speed when
the replay ends or is stopped. Without a simulator the offset that was in force before the replay is restored.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from .bus import bus as _default_bus
from .config import settings
from .models import PricePoint, clock_offset, realnow, set_clock_offset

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
BENCHMARK_SYMBOL = "USO"
#: Accounts always present in a score (others appear when they have fills in the replay).
SCORE_ACCOUNTS: tuple[str, ...] = ("donald", "bot", "jeffrey")
_KEEP_SESSIONS = 20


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
                 publish_signals: bool = True, replay_id: str | None = None, mode: str | None = None) -> None:
        self.db = db
        self.bus = bus or _default_bus
        self.simulator = simulator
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
        self.clock: datetime = self.start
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
        self.clock = self.start
        set_clock_offset(self.clock - realnow())
        self.status = "running"
        self.started_real = realnow()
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
            # bars stamped exactly at ``start`` belong to the first tick
            await self._publish_due(prev_clock - timedelta(microseconds=1))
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
                if self.clock >= self.end:
                    await self._finish("done", "end of window reached")
                    return
                if self.step_target is not None and self.clock >= self.step_target:
                    self.step_target = None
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
            await self.bus.publish("price", bar)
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
                await self.bus.publish("position", p)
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
            if prev_clock < s.ts <= self.clock:
                await self.bus.publish("signal", s)
                self.signals_published += 1

    async def _finish(self, status: str, reason: str) -> None:
        if self.status != "running":
            return
        self.status = status
        self.finished_real = realnow()
        self._restore_clock()
        await self._write_kv()
        log.warning("replay %s %s (%s): clock %s, %d/%d bars, %d positions, %d signals", self.id, status, reason,
                    self.clock.isoformat(), self.bars_published, len(self.bars), self.positions_published,
                    self.signals_published)
        await self._publish_sim("replay_done" if status == "done" else f"replay_{status}", reason=reason)
        _retire(self)

    def _restore_clock(self) -> None:
        """Give the clock back: the simulator's own time (and speed) if it runs, else the prior offset."""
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
        """End (23:59:59) of the next day after the clock that has a stored bar; ``end`` when there is none."""
        assert self.end is not None
        for b in self.bars[self._bar_idx:]:
            if b.ts > self.clock:
                return min(self.end, datetime.combine(b.ts.date(), datetime.max.time(), tzinfo=timezone.utc).replace(microsecond=0))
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

    async def has_note_today(self, account: str = "donald") -> bool:
        day = self.current_day().isoformat()
        for n in await self.notes():
            if n.get("account") == account and str(n.get("ts", "")).startswith(day):
                return True
        return False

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
        """Step mode: play exactly one trading day, then hold again. 409 unless waiting with today's donald note."""
        if not self.running:
            raise ReplayRefused(f"replay {self.id} is not running")
        if self.mode != "step":
            raise ReplayRefused("this replay runs freely at x%g; only a step-mode replay has days to step" % self.speed)
        if not self.waiting:
            raise ReplayRefused("the day is still playing; wait for the clock to hold")
        if not await self.has_note_today("donald"):
            raise ReplayRefused(f"no decision note from donald for {self.current_day().isoformat()} yet; "
                                "write the decision down before the clock moves")
        self.step_target = self.next_day_end()
        self.waiting = False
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

    def status_dict(self) -> dict[str, Any]:
        return {
            "replay_id": self.id, "status": self.status, "running": self.running,
            "start": self.start.isoformat(), "end": self.end.isoformat() if self.end else None,
            "speed": self.speed, "clock": self.clock.isoformat(), "pct": self.pct,
            "mode": self.mode, "waiting": bool(self.mode == "step" and self.running and self.waiting),
            "step_target": self.step_target.isoformat() if self.step_target else None, "steps": self.steps,
            "day": self.current_day().isoformat(),
            "symbols": list(self.symbols), "bars_total": len(self.bars), "bars_published": self.bars_published,
            "positions_published": self.positions_published, "signals_published": self.signals_published,
            "started_real": self.started_real.isoformat() if self.started_real else None,
            "finished_real": self.finished_real.isoformat() if self.finished_real else None,
            "error": self.error or None,
            "history": {"earliest": self.earliest.isoformat() if self.earliest else None,
                        "latest": self.latest.isoformat() if self.latest else None},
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
        window plus the start/end points. Benchmark: ``starting_cash`` into whole USO shares at the first
        replayed USO close, held to the last one.
        """
        start_cash = float(settings.get("trading.starting_cash", 100_000.0) or 100_000.0)
        assert self.end is not None
        bars = self.bars or await self.db.price_bars_between(self.symbols, self.start, self.end, uncapped=True)
        closes: dict[str, list[tuple[datetime, float]]] = {}
        for b in sorted(bars, key=lambda b: (b.ts, b.symbol)):
            closes.setdefault(b.symbol, []).append((b.ts, float(b.close)))
        last_close = {sym: pts[-1][1] for sym, pts in closes.items() if pts}

        accounts = list(SCORE_ACCOUNTS)
        try:
            for f in await self.db.fills(limit=1_000_000, account=None, replay_id=self.id):
                if f.account and f.account not in accounts:
                    accounts.append(f.account)
        except TypeError:  # db without replay_id filter support
            pass
        out_accounts: dict[str, Any] = {}
        for acct in accounts:
            out_accounts[acct] = await self._score_account(acct, start_cash, last_close)

        bench: dict[str, Any] = {"symbol": BENCHMARK_SYMBOL, "return_pct": 0.0, "max_drawdown_pct": 0.0, "shares": 0,
                                 "start_equity": start_cash, "end_equity": start_cash, "first_close": None,
                                 "last_close": None, "bars": 0}
        series = closes.get(BENCHMARK_SYMBOL) or []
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
        return {"replay_id": self.id, "status": self.status, "mode": self.mode,
                "window": {"start": self.start.isoformat(), "end": self.end.isoformat(), "clock": self.clock.isoformat(),
                           "bars": len(bars), "symbols": list(self.symbols)},
                "accounts": out_accounts, "benchmark_uso": bench, "verdict": verdict,
                "notes": await self.notes(),
                # SPEC's short keys, so both shapes work for the Simulation screen
                "donald": out_accounts.get("donald"), "bot": out_accounts.get("bot")}

    async def _score_account(self, acct: str, start_cash: float, last_close: dict[str, float]) -> dict[str, Any]:
        assert self.end is not None
        try:
            fills = await self.db.fills(limit=1_000_000, account=acct, replay_id=self.id)
        except TypeError:
            fills = [f for f in await self.db.fills(limit=1_000_000, account=acct)
                     if getattr(f, "replay_id", None) == self.id]
        rows: list[dict[str, Any]] = []
        getter = getattr(self.db, "equity_between", None)
        if getter is not None:
            try:
                rows = await getter(self.start, self.end, acct)
            except Exception:  # noqa: BLE001
                rows = []
        start_equity: float | None = None
        before = getattr(self.db, "equity_before", None)
        if before is not None:
            try:
                start_equity = await before(self.start, acct)
            except Exception:  # noqa: BLE001
                start_equity = None
        if start_equity is None:          # no equity history before the window: the account opened at starting_cash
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


def _retire(session: ReplaySession) -> None:
    global _active
    if _active is session:
        _active = None


async def start_replay(db: Any, start: Any, end: Any = None, speed: Any = None,
                       symbols: Optional[Iterable[str]] = None, *, simulator: Any = None, bus: Any = None,
                       **kwargs: Any) -> ReplaySession:
    """Create and start a session after the guards (409 live / 409 busy / 422 uncovered)."""
    global _active
    if live_trading_enabled():
        raise ReplayRefused("replay refused: trading.live_enabled is true (replay is paper-only, by rule)")
    if active() is not None:
        raise ReplayRefused(f"replay {_active.id} is already running; stop it first")  # type: ignore[union-attr]
    session = ReplaySession(db, start, end, speed, symbols, bus=bus, simulator=simulator, **kwargs)
    await session.start_session()
    _active = session
    _sessions[session.id] = session
    if len(_sessions) > _KEEP_SESSIONS:
        for sid in sorted(_sessions, key=lambda k: _sessions[k].started_real or datetime.min.replace(tzinfo=timezone.utc))[:-_KEEP_SESSIONS]:
            if _sessions[sid] is not _active:
                _sessions.pop(sid, None)
    return session


async def stop_active(reason: str = "stopped") -> bool:
    """Stop the running session if any; returns True when one was stopped."""
    s = active()
    if s is None:
        return False
    await s.stop(reason)
    return True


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
            s.clock = parse_when(rec["clock"])
        s.bars_published = int(rec.get("bars_published", 0) or 0)
        s.started_real = parse_when(rec["started_real"]) if rec.get("started_real") else None
        s.finished_real = parse_when(rec["finished_real"]) if rec.get("finished_real") else None
        _sessions.setdefault(s.id, s)
        return s
    except Exception as e:  # noqa: BLE001
        log.debug("replay: could not load %s from kv: %s", replay_id, e)
        return None


__all__ = ["ReplaySession", "ReplayError", "ReplayRefused", "ReplayUncovered", "start_replay", "stop_active",
           "current_id", "active", "get", "last", "load_from_kv", "parse_when", "clamp_speed", "max_drawdown_pct",
           "DEFAULT_SYMBOLS", "KV_KEY", "MIN_SPEED", "MAX_SPEED", "STEP_SPEED"]
