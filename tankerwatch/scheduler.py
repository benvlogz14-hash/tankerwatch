"""Scheduler: owns connector lifecycle, periodic analytics jobs and the in-memory log ring.

The scheduler is the only component that *starts* things. It

* builds connectors lazily by module name from ``tankerwatch.ingest`` (a module that is
  missing or fails to import is logged and skipped so the app still boots),
* decides which connectors run for the configured ``data_mode``
  (``simulation`` | ``live`` | ``hybrid``),
* wires the analytics ``CargoEngine`` to the ``position`` topic and instantiates the
  ``TradingBot`` singleton (both optional imports); in simulation it also runs the Markets
  module's ``SimEquityFeed`` (optional import) and auto-starts the paper bot at boot
  (``trading.autostart_paper``, default true, paper broker only; the bot applies the latest
  stored signal itself when it starts),
* runs periodic jobs as asyncio tasks: region statistics, signal recompute, equity
  snapshots and a daily prune,
* keeps a bounded ring buffer of the last 500 ``log`` bus messages (plus log lines
  synthesised from connector errors, orders, fills and signals) for ``/api/logs`` and the
  dashboard terminal.

Nothing here performs network I/O directly; connectors do that inside their own tasks.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import contextlib
import importlib
import logging
import os
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator, Any, Callable, Optional

from .bus import bus
from .config import redact_secrets, settings
from .ingest.base import Connector
from .models import ConnectorStatus, clock_offset, realnow, utcnow

log = logging.getLogger("tankerwatch.scheduler")

#: Ingest modules probed for ``CONNECTOR_CLASS``. Order == display order.
CONNECTOR_MODULES: tuple[str, ...] = (
    "aisstream", "aishub", "datalastic", "flights", "prices", "weather", "news", "simulator",
)
SIMULATOR = "simulator"
#: Data kinds a real connector can "cover"; in hybrid mode the simulator fills the rest.
REAL_KINDS: tuple[str, ...] = ("ais", "flights", "prices", "weather")
LOG_RING_SIZE = 500
GLOBAL_REGION = "GLOBAL"
#: R6 practice protocol: kv counters the trading routes read (``GET /api/trading/practice``). A UTC day counts
#: once, and only when a live AIS connector and a live (non-simulated) price both delivered that day.
PRACTICE_REAL_DAYS_KEY = "practice:real_days"
PRACTICE_LAST_REAL_DAY_KEY = "practice:last_real_day"
PRACTICE_STARTED_KEY = "practice:started_at"


def _is_truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _level_name(levelno: int) -> str:
    if levelno >= logging.ERROR:
        return "error"
    if levelno >= logging.WARNING:
        return "warn"
    if levelno >= logging.INFO:
        return "info"
    return "debug"


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _iso_ts_le(ts: str, cap_iso: str) -> bool:
    """``ts <= cap`` for two ISO stamps; a stamp that does not parse counts as later (hidden under a cap)."""
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t <= datetime.fromisoformat(cap_iso)


def make_log_entry(msg: str, level: str = "info", source: str = "app", ts: Optional[datetime] = None) -> dict[str, Any]:
    """Build a normalised log entry as used on the ``log`` topic and in ``/api/logs``."""
    return {"ts": (ts or utcnow()).isoformat(), "level": level, "source": source, "msg": redact_secrets(str(msg))}


def normalise_log(data: Any) -> dict[str, Any]:
    """Coerce whatever another module published on ``log`` into a standard entry."""
    if isinstance(data, dict):
        d = dict(data)
        d.setdefault("ts", utcnow().isoformat())
        d.setdefault("level", "info")
        d.setdefault("source", d.pop("name", "app"))
        if "msg" not in d:
            for alt in ("text", "message", "line", "detail"):
                if alt in d:
                    d["msg"] = d.pop(alt)
                    break
            else:
                d["msg"] = ""
        for alt in ("text", "message", "line"):
            d.pop(alt, None)
        if isinstance(d["ts"], datetime):
            d["ts"] = d["ts"].isoformat()
        d["msg"] = redact_secrets(str(d["msg"]))
        return d
    if hasattr(data, "model_dump"):
        return normalise_log(data.model_dump(mode="json"))
    return make_log_entry(str(data))


class _BusLogHandler(logging.Handler):
    """Forwards ``tankerwatch.*`` log records to the bus ``log`` topic (thread-safe)."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__(level=logging.INFO)
        self._loop = loop

    def emit(self, record: logging.LogRecord) -> None:  # noqa: D401
        try:
            if self._loop.is_closed() or getattr(record, "tw_bus", False):   # already published by the source itself
                return
            source = record.name.split(".")[-1] if record.name.startswith("tankerwatch") else record.name
            entry = make_log_entry(record.getMessage(), _level_name(record.levelno), source,
                                   datetime.fromtimestamp(record.created, tz=timezone.utc))
            self._loop.call_soon_threadsafe(bus.publish_nowait, "log", entry)
        except Exception:  # noqa: BLE001 - never let logging break the app
            pass


class Scheduler:
    """Starts/stops connectors and periodic jobs; central health & log registry.

    Usage (inside a running event loop)::

        sched = Scheduler(db)
        await sched.start()
        ...
        await sched.stop()
    """

    def __init__(self, db: Any = None) -> None:
        self.db = db
        self.connectors: dict[str, Connector] = {}
        self.skipped: dict[str, str] = {}          # module -> reason it could not be loaded
        self.cargo_engine: Any = None
        self.bot: Any = None
        self.sim_feed: Any = None                  # analytics.markets.SimEquityFeed (simulation mode, optional module)
        self._sim_feed_task: Optional[asyncio.Task] = None
        self.started_at: Optional[datetime] = None
        self.logs: deque[dict[str, Any]] = deque(maxlen=LOG_RING_SIZE)
        self.last_region_stats_at: Optional[datetime] = None
        self.last_signal_at: Optional[datetime] = None
        self._tasks: list[asyncio.Task] = []
        self._unsubs: list[Callable[[], None]] = []
        self._log_handler: Optional[_BusLogHandler] = None
        self._last_status_detail: dict[str, str] = {}
        self._first_region_done = asyncio.Event()
        self._running = False

    # ------------------------------------------------------------------ config
    @property
    def data_mode(self) -> str:
        mode = settings.data_mode.lower()
        return mode if mode in ("simulation", "live", "hybrid") else "simulation"

    @property
    def disabled(self) -> bool:
        """``TW_APP__NO_SCHEDULER=1`` builds connector objects but never starts anything.

        The environment variable is honoured directly as well, so the kill switch works even
        when ``settings`` was built before the variable was exported (e.g. in test suites).
        """
        return _is_truthy(settings.get("app.no_scheduler", False)) or \
            _is_truthy(os.environ.get("TW_APP__NO_SCHEDULER", ""))

    @property
    def running(self) -> bool:
        return self._running

    #: Live-mode cadence in real seconds.
    LIVE_INTERVALS: dict[str, float] = {"region_stats": 600.0, "signal": 3600.0, "equity": 300.0, "prune": 86400.0}
    #: Simulation-mode cadence in *simulated* hours; converted to real seconds with the simulator's speed factor
    #: (x60 => 1 real second per simulated hour), so a 60-day-in-an-hour simulation still gets ~daily signals.
    SIM_INTERVALS_H: dict[str, float] = {"region_stats": 6.0, "signal": 24.0, "equity": 6.0, "prune": 24.0 * 7}
    MIN_INTERVAL_S = 5.0

    def sim_speed_factor(self) -> float:
        """Simulated minutes per real second: the running simulator's current speed (``POST /api/sim/speed``
        changes it at runtime), else config ``connectors.simulator.speed_factor``. A paused simulator (speed 0)
        keeps the configured cadence so the jobs neither stop nor spin."""
        sim = self.connectors.get(SIMULATOR) if isinstance(getattr(self, "connectors", None), dict) else None
        live = getattr(sim, "speed_factor", None)
        try:
            if live is not None and float(live) > 0:
                return max(1e-6, float(live))
        except (TypeError, ValueError):
            pass
        try:
            return max(1e-6, float(settings.get("connectors.simulator.speed_factor", 60.0) or 60.0))
        except (TypeError, ValueError):
            return 60.0

    def interval(self, job: str) -> float:
        """Real seconds between runs of ``job`` for the current data mode."""
        live = self.LIVE_INTERVALS[job]
        if self.data_mode != "simulation":
            return live
        sim_hours = self.SIM_INTERVALS_H[job]
        real = sim_hours * 3600.0 / (self.sim_speed_factor() * 60.0)
        return float(min(live, max(self.MIN_INTERVAL_S, real)))

    # ------------------------------------------------------------ connectors
    def build_connectors(self) -> dict[str, Connector]:
        """Import every ingest module lazily and instantiate its ``CONNECTOR_CLASS``."""
        self.connectors = {}
        self.skipped = {}
        for mod_name in CONNECTOR_MODULES:
            try:
                mod = importlib.import_module(f"tankerwatch.ingest.{mod_name}")
                cls = getattr(mod, "CONNECTOR_CLASS", None)
                if cls is None:
                    raise AttributeError("module has no CONNECTOR_CLASS")
                conn = cls()
                if not isinstance(conn, Connector):
                    raise TypeError(f"{cls.__name__} is not a Connector")
                self.connectors[conn.name] = conn
            except Exception as e:  # noqa: BLE001 - sibling module may not exist yet
                reason = f"{type(e).__name__}: {e}"
                self.skipped[mod_name] = reason
                log.warning("connector %s unavailable: %s", mod_name, reason)
        return self.connectors

    def _covers(self, conn: Connector) -> bool:
        """True when a *real* connector is enabled and has its key (so it will actually run)."""
        return conn.enabled() and conn.key_present()

    def coverage_gaps(self) -> set[str]:
        """Data kinds with no runnable real connector (used in hybrid mode)."""
        covered = {c.kind for n, c in self.connectors.items() if n != SIMULATOR and self._covers(c)}
        return {k for k in REAL_KINDS if k not in covered}

    def active_connector_names(self) -> list[str]:
        """Connectors that should run under the current data mode."""
        mode = self.data_mode
        names: list[str] = []
        real = [n for n in self.connectors if n != SIMULATOR]
        if mode == "simulation":
            if SIMULATOR in self.connectors:
                names.append(SIMULATOR)
        elif mode == "live":
            names.extend(n for n in real if self.connectors[n].enabled())
        else:  # hybrid
            names.extend(n for n in real if self._covers(self.connectors[n]))
            gaps = self.coverage_gaps()
            if SIMULATOR in self.connectors and (gaps or not names):
                names.append(SIMULATOR)
        return names

    async def _start_connectors(self) -> None:
        active = set(self.active_connector_names())
        gaps = self.coverage_gaps() if self.data_mode == "hybrid" else set()
        for name, conn in self.connectors.items():
            if name not in active:
                state = "disabled"
                if name == SIMULATOR:
                    detail = f"off in {self.data_mode} mode"
                elif self.data_mode == "simulation":
                    detail = "off in simulation mode"
                elif not conn.enabled():
                    detail = "disabled in config"
                elif not conn.key_present():
                    detail = f"missing API key: {', '.join(conn.key_names)}"
                else:
                    detail = "not active"
                conn.status.state = state  # type: ignore[assignment]
                conn.status.detail = detail
                conn.status.key_present = conn.key_present()
                continue
            if name == SIMULATOR and gaps and hasattr(conn, "fill_kinds"):
                try:
                    setattr(conn, "fill_kinds", set(gaps))
                except Exception:  # noqa: BLE001
                    pass
            try:
                await conn.start()
            except Exception as e:  # noqa: BLE001
                log.exception("failed to start connector %s", name)
                conn.status.state = "error"  # type: ignore[assignment]
                conn.status.detail = f"{type(e).__name__}: {e}"
        self._push(make_log_entry(
            f"data mode {self.data_mode}: running {', '.join(sorted(active)) or 'nothing'}"
            + (f"; simulator filling {', '.join(sorted(gaps))}" if gaps and SIMULATOR in active else ""),
            "info", "scheduler"))

    async def _stop_connectors(self) -> None:
        for name, conn in list(self.connectors.items()):
            try:
                await conn.stop()
            except Exception:  # noqa: BLE001
                log.exception("failed to stop connector %s", name)

    async def start_connector(self, name: str) -> ConnectorStatus:
        conn = self.connectors[name]
        await conn.start()
        return conn.status

    async def stop_connector(self, name: str) -> ConnectorStatus:
        conn = self.connectors[name]
        await conn.stop()
        return conn.status

    async def test_connector(self, name: str) -> tuple[bool, str]:
        conn = self.connectors[name]
        try:
            return await asyncio.wait_for(conn.test(), timeout=30)
        except asyncio.TimeoutError:
            return False, "test timed out after 30s"
        except Exception as e:  # noqa: BLE001
            return False, redact_secrets(f"{type(e).__name__}: {e}")

    # ------------------------------------------------------- analytics/trading
    def _ensure_cargo_engine(self) -> None:
        if self.cargo_engine is not None:
            return
        try:
            mod = importlib.import_module("tankerwatch.analytics.cargo")
            cls = getattr(mod, "CargoEngine")
            try:
                engine = cls(self.db)
            except TypeError:
                engine = cls()
            self.cargo_engine = engine
            already = any(getattr(h, "__self__", None) is engine for h in bus._subs.get("position", []))
            if not already and hasattr(engine, "on_position"):
                self._unsubs.append(bus.subscribe("position", engine.on_position))
            log.info("cargo engine attached")
        except Exception as e:  # noqa: BLE001
            log.warning("cargo engine unavailable: %s: %s", type(e).__name__, e)

    def _ensure_bot(self) -> None:
        if self.bot is not None:
            return
        try:
            mod = importlib.import_module("tankerwatch.trading.bot")
            get_bot = getattr(mod, "get_bot")
            self.bot = get_bot(self.db)
            log.info("trading bot ready (broker=%s)", settings.get("trading.broker", "paper"))
        except Exception as e:  # noqa: BLE001
            log.warning("trading bot unavailable: %s: %s", type(e).__name__, e)

    # ------------------------------------------------------- simulated equities
    SIM_FEED_MODULE = "tankerwatch.analytics.markets"

    def _load_sim_feed_class(self) -> Any:
        """``SimEquityFeed`` from the Markets module, or ``None`` when that module is not installed (it ships separately)."""
        try:
            mod = importlib.import_module(self.SIM_FEED_MODULE)
        except ImportError as e:
            log.debug("simulated equity feed unavailable: %s", e)
            return None
        cls = getattr(mod, "SimEquityFeed", None)
        if cls is None:
            log.debug("%s has no SimEquityFeed; equities stay static", self.SIM_FEED_MODULE)
        return cls

    async def _start_sim_feed(self) -> None:
        """In simulation mode, keep the Markets watchlist moving off the simulator's WTI ticks (no-op elsewhere)."""
        if self.data_mode != "simulation" or self.db is None or self.sim_feed is not None:
            return
        cls = self._load_sim_feed_class()
        if cls is None:
            return
        try:
            feed = cls(self.db)
            await feed.start()
        except Exception as e:  # noqa: BLE001 - optional component must never block the scheduler
            log.warning("simulated equity feed failed to start: %s: %s", type(e).__name__, e)
            return
        self.sim_feed = feed
        log.info("simulated equity feed started")

    async def _stop_sim_feed(self) -> None:
        task, self._sim_feed_task = self._sim_feed_task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        feed, self.sim_feed = self.sim_feed, None
        if feed is not None:
            try:
                await feed.stop()
            except Exception:  # noqa: BLE001
                log.exception("simulated equity feed stop failed")

    def _spawn_sim_feed(self) -> None:
        """Start the feed in the background: its first start back-fills a year of bars for 20 tickers."""
        if self.data_mode != "simulation" or self.db is None:
            return

        async def runner() -> None:
            try:
                await self._start_sim_feed()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("simulated equity feed crashed on start")
        self._sim_feed_task = asyncio.create_task(runner(), name="job:sim_feed")

    # ------------------------------------------------------------ paper bot
    def paper_autostart_wanted(self) -> bool:
        """SPEC Paper Desk: in simulation the paper bot starts itself (``trading.autostart_paper``, default true)."""
        return (self.data_mode == "simulation"
                and str(settings.get("trading.broker", "paper")).lower() == "paper"
                and _is_truthy(settings.get("trading.autostart_paper", True)))

    async def _autostart_bot(self) -> bool:
        """Boot-time bot start, the ONE implementation (api.py never starts the bot itself).

        ``trading.autostart`` (any broker, default false) or, in simulation with the paper broker,
        ``trading.autostart_paper`` (default true) so paper trades appear on first run. Called from
        :meth:`start` only, so a later manual Stop sticks for the rest of the process.
        """
        if self.bot is None or getattr(self.bot, "running", False):
            return False
        legacy = _is_truthy(settings.get("trading.autostart", False))
        if not (legacy or self.paper_autostart_wanted()):
            return False
        try:
            await self.bot.start()
        except Exception as e:  # noqa: BLE001
            log.warning("bot autostart failed: %s", e)
            return False
        if not getattr(self.bot, "running", False):      # bot.start() returns quietly when its broker is unavailable
            return False
        why = "trading.autostart" if legacy else "trading.autostart_paper"
        self._push(make_log_entry(f"bot auto-started ({why})", "info", "scheduler"))
        return True

    @property
    def _analytics_lock(self) -> "asyncio.Lock":
        """Held while a history write (region stats, signal, equity) is in flight; a replay takes it before it
        takes the clock, so no live row is stamped with the replay's id (Donald's finding 16)."""
        lock = getattr(self, "_analytics_lock_", None)
        if lock is None:
            lock = asyncio.Lock()
            self._analytics_lock_ = lock
        return lock

    @asynccontextmanager
    async def replay_takeover(self) -> "AsyncIterator[None]":
        """For ``replay.start_session``: flush the cargo engine's buffered live estimates and wait for the running
        analytics job to finish, then hold the jobs off while the caller takes the clock and registers the replay
        (after which the timers stand down on their own)."""
        engine = self.cargo_engine
        if engine is not None:
            try:
                await engine.flush()
            except Exception as e:  # noqa: BLE001
                log.warning("replay takeover: cargo flush failed: %s", e)
        async with self._analytics_lock:
            yield

    def _paused_sim_time(self) -> "datetime | None":
        """The frozen simulated instant while the simulator is paused, else None (then the clock is live).

        Paused, ``utcnow()`` still jitters by milliseconds between the simulator's offset re-assertions, so a job
        stamping ``utcnow()`` would store a fresh row set every pass instead of refreshing one (Donald's 17)."""
        sim = getattr(self, "simulator", None)
        if sim is None:
            sim = (getattr(self, "connectors", None) or {}).get("simulator")
        if sim is None or not getattr(sim, "paused", False):
            return None
        return getattr(sim, "sim_time", None)

    async def compute_region_stats(self) -> list[Any]:
        """Run ``analytics.fleet.compute_region_stats`` once; returns stored rows (or [])."""
        if self.db is None:
            return []
        try:
            mod = importlib.import_module("tankerwatch.analytics.fleet")
            async with self._analytics_lock:
                rows = await mod.compute_region_stats(self.db, now=self._paused_sim_time())
            self.last_region_stats_at = utcnow()
            return list(rows or [])
        except ModuleNotFoundError as e:
            log.debug("region stats skipped: %s", e)
        except Exception as e:  # noqa: BLE001
            log.warning("region stats failed: %s: %s", type(e).__name__, e)
        return []

    async def recompute_signal(self) -> Any:
        """Run ``analytics.signals.compute_signal`` once (it stores + publishes; publishing here too would
        make the trading bot see every signal twice)."""
        if self.db is None:
            return None
        try:
            mod = importlib.import_module("tankerwatch.analytics.signals")
            async with self._analytics_lock:
                sig = await mod.compute_signal(self.db)   # stores the signal and publishes it on the 'signal' topic
            self.last_signal_at = utcnow()
            return sig
        except ModuleNotFoundError as e:
            log.debug("signal skipped: %s", e)
        except Exception as e:  # noqa: BLE001
            log.warning("signal recompute failed: %s: %s", type(e).__name__, e)
        return None

    async def snapshot_equity(self) -> None:
        if self.bot is None or self.db is None:
            return
        try:
            pf = await self.bot.portfolio()
            if getattr(pf, "stale", False) or not float(pf.equity) > 0:
                log.debug("equity snapshot skipped: broker read stale")
                return
            async with self._analytics_lock:
                await self.db.add_equity(pf.ts, float(pf.equity), float(pf.cash))
        except Exception as e:  # noqa: BLE001
            log.debug("equity snapshot failed: %s", e)

    async def count_real_day(self) -> bool:
        """R6: one more real-data day when live/hybrid AIS **and** a live price both delivered today.

        Writes kv ``practice:real_days`` (integer string), ``practice:last_real_day`` (UTC date) and, the first
        time, ``practice:started_at``. Simulated data never counts: nothing happens in simulation mode or
        when the latest price of the traded instrument came from the simulator. Replayed history never counts
        either: the counter stands down while a blind replay runs or the process clock is offset at all, and
        "today" and the price's age are measured on the WALL clock, so a replay that moves the clock into the
        past cannot have historical dates counted as real-data days. Returns True when a day was added.
        """
        if self.data_mode not in ("live", "hybrid") or self.db is None:
            return False
        if self._replay_owns_analytics() or clock_offset() != timedelta(0):
            log.debug("practice day count skipped: a replay owns the clock / the clock is offset")
            return False
        try:
            now = realnow()
            today = now.date().isoformat()
            if await self.db.get_kv(PRACTICE_LAST_REAL_DAY_KEY) == today:
                return False
            ais_live = any(c.status.state == "live" for n, c in self.connectors.items() if c.kind == "ais" and n != SIMULATOR)
            px = await self.db.latest_price(str(settings.get("trading.instrument", "USO")))
            px_live = (px is not None and not str(px.source or "").lower().startswith(("simulator", "sim"))
                       and abs(now - px.ts) < timedelta(days=1))   # a daily bar sits at 23:59:59 today
            if not (ais_live and px_live):
                return False
            n = int(float(await self.db.get_kv(PRACTICE_REAL_DAYS_KEY) or 0)) + 1
            await self.db.set_kv(PRACTICE_REAL_DAYS_KEY, str(n))
            await self.db.set_kv(PRACTICE_LAST_REAL_DAY_KEY, today)
            if not await self.db.get_kv(PRACTICE_STARTED_KEY):
                await self.db.set_kv(PRACTICE_STARTED_KEY, now.isoformat())
                self._push(make_log_entry("practice protocol clock started (R6): first live AIS position + live price",
                                          "info", "scheduler"))
            self._push(make_log_entry(f"practice: real-data day {n} counted (R6)", "info", "scheduler"))
            return True
        except Exception as e:  # noqa: BLE001
            log.debug("practice day count skipped: %s", e)
            return False

    async def prune(self) -> None:
        if self.db is None:
            return
        try:
            keep = int(settings.get("signals.lookback_days", 60)) + 7
            result = await self.db.prune(keep_days=keep, keep_intraday_days=7, keep_history_days=max(400, keep))
            if isinstance(result, dict) and any(result.values()):
                log.info("prune: %s", {k: v for k, v in result.items() if v})
        except TypeError:
            await self.db.prune(keep_days=int(settings.get("signals.lookback_days", 60)) + 7)
        except Exception as e:  # noqa: BLE001
            log.warning("prune failed: %s", e)

    # ------------------------------------------------------------------ jobs
    async def _sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    async def _positions_available(self) -> bool:
        """True once at least one recent position is stored (the simulator may still be back-filling)."""
        if self.db is None:
            return False
        try:
            cur = await self.db.conn.execute("SELECT 1 FROM positions WHERE ts>=? LIMIT 1",
                                             ((utcnow() - timedelta(hours=48)).isoformat(),))
            return (await cur.fetchone()) is not None
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _replay_owns_analytics() -> bool:
        """True while a blind replay runs: it recomputes fleet totals and the composite score at every hold point
        (Donald's finding 11), so the real-time timers here must not fire in between, or the bot would trade on a
        signal computed at a random moment and two replays over the same data would differ (finding 14)."""
        try:
            from . import replay
            return replay.active() is not None
        except Exception:  # noqa: BLE001
            return False

    async def _job_region_stats(self) -> None:
        await self._sleep(8.0 if self.data_mode == "simulation" else 30.0)
        # Never aggregate an empty fleet: on first start the simulator is still writing 60 days of history,
        # and a stored all-zero snapshot would show up as a 100% "drop" in supply on water.
        waited = 0.0
        while not await self._positions_available() and waited < 300.0:
            await self._sleep(2.0)
            waited += 2.0
        while True:
            if self._replay_owns_analytics():
                log.debug("region_stats timer: a replay owns the clock, standing down")
                await self._sleep(2.0)
                continue
            await self.compute_region_stats()
            if not self._first_region_done.is_set():
                self._first_region_done.set()
                await self.recompute_signal()
            await self._sleep(self.interval("region_stats"))

    async def _job_signal(self) -> None:
        while True:
            await self._sleep(self.interval("signal"))
            if self._replay_owns_analytics():
                log.debug("signal timer: a replay owns the clock, standing down")
                continue
            await self.recompute_signal()

    async def _job_equity(self) -> None:
        while True:
            await self._sleep(self.interval("equity"))
            if self._replay_owns_analytics():
                # the paper broker snapshots a replay book at every replayed bar; a real-time snapshot in between
                # would give two identical replays different equity curves (verifier's finding after Donald's 14)
                continue
            await self.snapshot_equity()

    async def _job_prune(self) -> None:
        await self._sleep(60.0)
        while True:
            await self.prune()
            await self._sleep(self.interval("prune"))

    PRACTICE_CHECK_S = 600.0

    async def _job_practice(self) -> None:
        """R6 day counter: checks every 10 real minutes in live/hybrid (cheap: two kv reads and one price read)."""
        if self.data_mode not in ("live", "hybrid"):
            return
        await self._sleep(120.0)
        while True:
            if self._replay_owns_analytics():
                # replayed history is not live running: the day counter stands down like the other analytics jobs
                log.debug("practice timer: a replay owns the clock, standing down")
            else:
                await self.count_real_day()
            await self._sleep(self.PRACTICE_CHECK_S)

    async def _job_race(self) -> None:
        """The Race (trading/race.py): once an hour, live mode only, write down what each rule wants. Never trades."""
        if self.data_mode != "live":
            return
        from .trading import race
        await self._sleep(20.0)
        while True:
            if not self._replay_owns_analytics():
                await race.step(self.db)
            await self._sleep(3600.0)

    async def _job_pulse(self) -> None:
        """Ship pulse (trading/pulse.py): once an hour, live mode only. Pretend trades in its own record, never an order."""
        if self.data_mode != "live":
            return
        from .trading import pulse
        await self._sleep(90.0)
        while True:
            if not self._replay_owns_analytics():
                try:
                    await pulse.step(self.db)
                except Exception:  # noqa: BLE001  one bad hour must not end the record
                    log.exception("ship pulse failed, trying again next time")
            await self._sleep(600.0)

    async def _job_wednesday(self) -> None:
        """The Wednesday number (analytics/wednesday.py): once an hour, live mode only. A guess about barrels, never about a price."""
        if self.data_mode != "live":
            return
        from .analytics import wednesday
        await self._sleep(120.0)
        while True:
            if not self._replay_owns_analytics():
                try:
                    await wednesday.step(self.db)
                except Exception:  # noqa: BLE001  the EIA page may be down for an hour
                    log.exception("Wednesday number failed, trying again next hour")
            await self._sleep(3600.0)

    def _spawn(self, coro: Any, name: str) -> None:
        async def guarded() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("job %s crashed", name)
        self._tasks.append(asyncio.create_task(guarded(), name=f"job:{name}"))

    def _start_jobs(self) -> None:
        self._first_region_done.clear()
        self._spawn(self._job_region_stats(), "region_stats")
        self._spawn(self._job_signal(), "signal")
        self._spawn(self._job_equity(), "equity")
        self._spawn(self._job_prune(), "prune")
        self._spawn(self._job_practice(), "practice")
        self._spawn(self._job_race(), "race")
        self._spawn(self._job_pulse(), "pulse")
        self._spawn(self._job_wednesday(), "wednesday")

    async def _stop_jobs(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks = []

    # ------------------------------------------------------------------- logs
    def _push(self, entry: dict[str, Any]) -> None:
        """Append to the ring, skipping an exact repeat of the previous line (logger + bus double-publish)."""
        if self.logs:
            last = self.logs[-1]
            if last.get("msg") == entry.get("msg") and last.get("level") == entry.get("level") and entry.get("msg"):
                return
        self.logs.append(entry)

    def log_lines(self, limit: int = 200, level: Optional[str] = None,
                  upto: Optional[datetime] = None) -> list[dict[str, Any]]:
        """Most recent ``limit`` log entries, oldest first.

        ``upto``: only entries stamped at or before it (the replay clock while a blind replay runs: a line logged
        at a later app clock carries that clock's prices and fills, BR-4). An entry without a parsable stamp is
        hidden too while ``upto`` is set."""
        items = list(self.logs)
        if level:
            items = [e for e in items if e.get("level") == level]
        if upto is not None:
            cap = _iso(upto)
            items = [e for e in items if isinstance(e.get("ts"), str) and _iso_ts_le(e["ts"], cap)]
        return items[-max(0, limit):]

    async def _on_bus(self, topic: str, data: Any) -> None:
        """Wildcard subscriber: collects ``log`` and synthesises lines from other topics."""
        try:
            if topic == "log":
                self._push(normalise_log(data))
            elif topic == "status":
                st = getattr(data, "state", None)
                name = getattr(data, "name", "?")
                detail = getattr(data, "detail", "")
                key = f"{st}:{detail}"
                if st in ("error", "degraded") and self._last_status_detail.get(name) != key:
                    self._push(make_log_entry(f"{name}: {detail}", "error" if st == "error" else "warn", name))
                self._last_status_detail[name] = key
            elif topic == "order":
                self._push(make_log_entry(
                    f"ORDER {getattr(data, 'side', '?').upper()} {getattr(data, 'qty', '?')} {getattr(data, 'symbol', '?')} "
                    f"{getattr(data, 'type', '')} [{getattr(data, 'status', '')}]", "info", "trading"))
            elif topic == "fill":
                self._push(make_log_entry(
                    f"FILL {getattr(data, 'side', '?').upper()} {getattr(data, 'qty', '?')} {getattr(data, 'symbol', '?')} "
                    f"@ {getattr(data, 'price', '?')}", "info", "trading"))
            elif topic == "signal":
                self._push(make_log_entry(
                    f"SIGNAL {getattr(data, 'direction', '?')} strength={getattr(data, 'strength', 0):.2f} "
                    f"z={getattr(data, 'zscore', None)}", "info", "signals"))
        except Exception:  # noqa: BLE001 - must never raise (bus would log → loop)
            pass

    def _attach_logging(self) -> None:
        if self._log_handler is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._log_handler = _BusLogHandler(loop)
        logging.getLogger("tankerwatch").addHandler(self._log_handler)

    def _detach_logging(self) -> None:
        if self._log_handler is not None:
            logging.getLogger("tankerwatch").removeHandler(self._log_handler)
            self._log_handler = None

    # ------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        """Build connectors, attach analytics/trading, start connectors and periodic jobs."""
        if self._running:
            return
        self.started_at = self.started_at or realnow()
        self._unsubs.append(bus.subscribe("*", self._on_bus))
        self._attach_logging()
        self.build_connectors()
        if self.disabled:
            self._push(make_log_entry("scheduler disabled (app.no_scheduler); connectors not started", "warn", "scheduler"))
            self._running = True
            return
        self._ensure_cargo_engine()
        self._ensure_bot()
        self._broker_name = str(settings.get("trading.broker", "paper"))
        await self._autostart_bot()
        await self._start_connectors()
        self._spawn_sim_feed()
        self._start_jobs()
        self._running = True
        log.info("scheduler started (mode=%s, connectors=%d, skipped=%d)",
                 self.data_mode, len(self.connectors), len(self.skipped))

    async def apply_broker_change(self) -> bool:
        """Rebuild the bot's broker if ``trading.broker`` changed since the bot was created. Returns True if swapped."""
        new = str(settings.get("trading.broker", "paper"))
        old = getattr(self, "_broker_name", None)
        if self.bot is None or old == new:
            self._broker_name = new
            return False
        self._push(make_log_entry(f"trading.broker changed {old} -> {new}; rebuilding broker", "warn", "scheduler"))
        rebuild = getattr(self.bot, "rebuild_broker", None)
        if rebuild is not None:
            await rebuild()
        else:  # minimal bot without rebuild support: recreate it
            if getattr(self.bot, "running", False):
                await self.bot.stop()
            self.bot = None
            self._ensure_bot()
        self._broker_name = new
        return True

    # ------------------------------------------------------------ database per data mode
    def simulator(self) -> Any:
        """The simulator connector instance if built (the replay driver pauses/resumes it), else ``None``."""
        return self.connectors.get(SIMULATOR)

    async def _stop_replay(self, reason: str = "scheduler restart") -> None:
        """Stop a running replay session (optional module) before connectors or the database change."""
        try:
            mod = importlib.import_module("tankerwatch.replay")
        except ImportError:
            return
        try:
            stopped = await mod.stop_active(reason)
            if stopped:
                self._push(make_log_entry(f"replay stopped: {reason}", "warn", "scheduler"))
        except Exception as e:  # noqa: BLE001
            log.warning("replay stop failed: %s", e)

    async def apply_data_mode_db(self) -> bool:
        """One database per data mode: make ``self.db`` the file of the current ``data_mode``.

        The shared :class:`~tankerwatch.db.Database` is re-pointed *in place* (``switch_mode``), so
        ``app.state.db``, ``get_db()`` and the bot keep working without being told. The bot's paper books
        were replayed from the old file, so its broker is rebuilt afterwards. Returns True when the file changed.
        Defensive: a ``db`` without ``switch_mode`` (tests, foreign objects) is left alone.
        """
        switch = getattr(self.db, "switch_mode", None)
        if switch is None:
            return False
        try:
            changed = bool(await switch(self.data_mode))
        except Exception as e:  # noqa: BLE001
            log.exception("database switch to data_mode %s failed", self.data_mode)
            self._push(make_log_entry(f"database switch failed: {e}", "error", "scheduler"))
            return False
        if not changed:
            return False
        self._push(make_log_entry(f"data mode {self.data_mode}: opened {Path(self.db.path).name}", "warn", "scheduler"))
        self._first_region_done.clear()
        self.last_region_stats_at = None
        self.last_signal_at = None
        if self.bot is not None:
            rebuild = getattr(self.bot, "rebuild_broker", None)
            try:
                if rebuild is not None:
                    await rebuild()           # re-reads orders/fills from the new file
                elif getattr(self.bot, "running", False):
                    await self.bot.stop()
                    self.bot = None
                    self._ensure_bot()
            except Exception as e:  # noqa: BLE001
                log.warning("bot rebuild after database switch failed: %s", e)
        return True

    async def restart(self) -> None:
        """Re-read settings and restart connectors + jobs (after a config change). Also applies a
        changed ``trading.broker`` to the bot (the bot is otherwise left alone) and, when ``data_mode``
        changed, swaps the database to that mode's file (:meth:`apply_data_mode_db`)."""
        self._push(make_log_entry("configuration changed; restarting connectors", "info", "scheduler"))
        await self._stop_replay()
        await self._stop_jobs()
        await self._stop_sim_feed()
        await self._stop_connectors()
        with contextlib.suppress(Exception):
            await self.apply_data_mode_db()
        self.build_connectors()
        with contextlib.suppress(Exception):
            await self.apply_broker_change()
        if self.disabled:
            return
        await self._start_connectors()
        self._spawn_sim_feed()
        self._start_jobs()

    async def stop(self) -> None:
        """Stop jobs, the simulated equity feed, connectors and the bot; detach bus/logging hooks."""
        await self._stop_replay("scheduler shutdown")
        await self._stop_jobs()
        await self._stop_sim_feed()
        await self._stop_connectors()
        if self.bot is not None and getattr(self.bot, "running", False):
            try:
                await self.bot.stop()
            except Exception:  # noqa: BLE001
                log.exception("bot stop failed")
        for unsub in self._unsubs:
            try:
                unsub()
            except Exception:  # noqa: BLE001
                pass
        self._unsubs = []
        self._detach_logging()
        self._running = False
        log.info("scheduler stopped")

    # ---------------------------------------------------------------- status
    def bot_status(self) -> ConnectorStatus:
        """Synthetic broker/bot status row for the Connectors screen."""
        broker = str(settings.get("trading.broker", "paper"))
        requires_key = broker in ("alpaca",)
        key_present = settings.has_key("alpaca_key", "alpaca_secret") if broker == "alpaca" else True
        if self.bot is None:
            return ConnectorStatus(name="bot", kind="broker", state="idle", detail="trading module not loaded",
                                   requires_key=requires_key, key_present=key_present)
        running = bool(getattr(self.bot, "running", False))
        halted = bool(getattr(self.bot, "halted", False))
        reason = str(getattr(self.bot, "halt_reason", "") or "")
        if halted:
            state, detail = "error", f"halted: {reason}" if reason else "halted by risk limits"
        elif running:
            state, detail = "live", f"{broker} broker, strategy loop running"
        else:
            state, detail = "idle", f"{broker} broker, bot stopped"
        live = bool(settings.get("trading.live_enabled", False)) and settings.get("trading.live_ack") == "I UNDERSTAND"
        if live:
            detail += " — LIVE TRADING ARMED"
        return ConnectorStatus(name="bot", kind="broker", state=state, detail=detail, requires_key=requires_key,
                               key_present=key_present)

    async def statuses(self) -> list[ConnectorStatus]:
        out = [c.status.model_copy() for c in self.connectors.values()]
        out.append(self.bot_status())
        return out

    def budget(self) -> dict[str, Any]:
        """Committed monthly spend of connectors that are enabled vs. the configured cap."""
        cap = float(settings.get("budget.monthly_cap_usd", 150.0) or 0.0)
        items = []
        total = 0.0
        for name, c in self.connectors.items():
            cost = float(c.monthly_cost_usd or 0.0)
            counted = c.enabled() and cost > 0
            if counted:
                total += cost
            items.append({"name": name, "monthly_cost_usd": cost, "enabled": c.enabled(), "counted": counted})
        return {
            "cap_usd": cap,
            "committed_usd": round(total, 2),
            "remaining_usd": round(cap - total, 2),
            "pct": round(100.0 * total / cap, 1) if cap > 0 else 0.0,
            "over_budget": total > cap > 0,
            "items": items,
        }

    def uptime_seconds(self) -> float:
        if not self.started_at:
            return 0.0
        return (realnow() - self.started_at).total_seconds()

    def summary(self) -> dict[str, Any]:
        """Compact dict used by ``/api/status``."""
        return {
            "data_mode": self.data_mode,
            "running": self._running,
            "disabled": self.disabled,
            "active_connectors": self.active_connector_names(),
            "skipped_modules": self.skipped,
            "coverage_gaps": sorted(self.coverage_gaps()),
            "uptime_s": round(self.uptime_seconds(), 1),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_region_stats_at": self.last_region_stats_at.isoformat() if self.last_region_stats_at else None,
            "last_signal_at": self.last_signal_at.isoformat() if self.last_signal_at else None,
            "sim_feed": self.sim_feed is not None,
            "db": (self.db.info() if hasattr(self.db, "info") else {"path": str(getattr(self.db, "path", ""))}),
            "paper_autostart": self.paper_autostart_wanted(),
            "intervals_s": {j: self.interval(j) for j in ("region_stats", "signal", "equity", "prune")},
        }


__all__ = ["Scheduler", "CONNECTOR_MODULES", "make_log_entry", "normalise_log"]
