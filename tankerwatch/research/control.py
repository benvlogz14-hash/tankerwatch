"""Research sweep controller: start / pause / stop sweeps from the API with live progress on the event bus.

The Simulation screen (SPEC.md "Simulation screen") drives the research engine through four routes in
``api_research.py``; they all call into this module, which runs :func:`tankerwatch.research.sweeps.run_sweep` in a
background daemon thread (the sweep itself uses a ``spawn`` multiprocessing pool) so the API stays responsive:

* :func:`start_sweep` -> ``sweep_id`` (``RuntimeError`` if a sweep is already running)
* :func:`pause` / :func:`stop` -> :func:`status`
* :func:`status` -> ``{running, paused, sweep_id, done, total, rate_per_min, eta_s, current, last_error}``
* :func:`summary` / :func:`recent_runs` -> the knowledge store (one import for the routes)

:func:`bind` hands the controller the app's :class:`tankerwatch.bus.EventBus` and its event loop; everything the
sweep thread publishes goes through ``loop.call_soon_threadsafe(bus.publish_nowait, "research", payload)``.

Bus payloads on topic ``research`` (every one is ``json.dumps``-able):

``{event: "sweep_started", sweep_id, total, grid, days, scenarios, benchmark: [[t, v], ...]}``
    ``benchmark`` is the buy-and-hold USO-proxy equity curve of the first scenario frame (starting cash 100 000,
    whole shares, the same fee + spread as :func:`sweeps.research_backtest`), <= 200 points, evenly downsampled.
``{event: "run_done", sweep_id, run_id, scenario, params, metrics, equity, done, total, rate_per_min, eta_s}``
    one finished run (``equity`` <= 200 points). At most 10 of these per second: when runs finish faster the extra
    ones are batched into the same message under ``runs: [{run_id, scenario, params, metrics, equity}, ...]``
    (the top-level fields describe the first run of the batch, ``runs`` holds the *others*).
``{event: "paused" | "resumed" | "stopped" | "finished", sweep_id, done, total}``
``{event: "error", sweep_id, message}``
    always followed by a terminal ``finished`` event (``status()['last_error']`` keeps the message).

Pause keeps finished work and dispatches nothing new; stop terminates the pool, keeps the ``runs.jsonl`` lines
already appended and rebuilds the knowledge files so BRIEF.md reflects what finished. A finished sweep rebuilds
them too. No network, no AI calls.
"""
from __future__ import annotations

import logging
import math
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from . import main_db_path, research_dir
from . import knowledge
from . import sweeps
from .scenarios import DEFAULT_FLEET_SIZE, DEFAULT_SIM_SEEDS, DEFAULT_WARMUP_DAYS, build_scenarios, load_frame, materialize

log = logging.getLogger(__name__)

TOPIC = "research"
CURVE_POINTS = 200            #: max points per equity / benchmark curve on the bus
RUN_DONE_MIN_INTERVAL = 0.1   #: seconds between two run_done messages (10 / s); faster runs are batched
PARAM_KEYS: Sequence[str] = sweeps.PARAM_KEYS


# --------------------------------------------------------------------------------------------------------------
# pure helpers
# --------------------------------------------------------------------------------------------------------------
def downsample(points: Sequence[Sequence[Any]], n: int = CURVE_POINTS) -> list[list[Any]]:
    """Evenly thin a ``[[t, v], ...]`` curve to at most ``n`` points, always keeping the first and last."""
    pts = [list(p) for p in points]
    if len(pts) <= n:
        return pts
    idx = np.unique(np.linspace(0, len(pts) - 1, num=max(2, int(n))).round().astype(int))
    return [pts[i] for i in idx]


def benchmark_curve(frame: pd.DataFrame, days: int, starting_cash: float = sweeps.STARTING_CASH) -> list[list[Any]]:
    """Buy-and-hold equity curve of the USO proxy over the evaluation window of ``frame`` (R6 benchmark).

    Same construction as the benchmark inside :func:`sweeps.research_backtest`: buy whole shares on the first
    evaluation day with the fee + half-spread, hold, mark to market daily (a missing close carries the last price).
    """
    if frame is None or frame.empty or "close" not in frame.columns or len(frame.index) < 2:
        return []
    idx = frame.index
    days = max(1, int(days))
    eval_idx = idx[-days:] if days < len(idx) else idx[1:]
    closes = frame["close"]
    cash = float(starting_cash)
    shares: Optional[int] = None
    last_price: Optional[float] = None
    curve: list[list[Any]] = []
    for t in eval_idx:
        wti = closes.loc[t]
        try:
            w = float(wti)
            known = math.isfinite(w) and w > 0
        except (TypeError, ValueError):
            known = False
        price = sweeps.fund_price(w, t, eval_idx[0]) if known else last_price
        if price is None:
            curve.append([t.isoformat(), round(cash, 2)])
            continue
        last_price = price
        if shares is None:
            unit = price * (1.0 + sweeps.SPREAD_PCT) * (1.0 + sweeps.FEE_PCT)
            shares = int(cash // unit)
            cash -= shares * unit
        curve.append([t.isoformat(), round(cash + shares * price, 2)])
    return downsample(curve)


def params_subset(params: Mapping[str, Any]) -> dict[str, Any]:
    """The grid keys only (no resolved ``weights`` dict) for compact bus payloads."""
    return {k: params[k] for k in PARAM_KEYS if k in params}


def describe_run(scenario: Mapping[str, Any], params: Mapping[str, Any]) -> str:
    """Short one-line description of a run for ``status()['current']``."""
    p = params
    return (f"{scenario.get('id', scenario.get('name', '?'))} | {p.get('weights_profile', '?')} lb{p.get('lookback_days', '?')} "
            f"in{p.get('entry_threshold', '?')} out{p.get('exit_threshold', '?')} hold{p.get('hold_min_days', '?')} "
            f"cap{p.get('max_gross_pct', '?')} {p.get('sizing', '?')}")


def _metrics_subset(metrics: Mapping[str, Any]) -> dict[str, Any]:
    return {k: metrics.get(k, 0) for k in ("total_return", "max_drawdown", "sharpe", "vs_benchmark", "n_trades")}


def _run_payload(rec: Mapping[str, Any]) -> dict[str, Any]:
    return {"run_id": rec.get("run_id"), "scenario": dict(rec.get("scenario") or {}),
            "params": params_subset(rec.get("params") or {}), "metrics": _metrics_subset(rec.get("metrics") or {}),
            "equity": downsample(rec.get("equity_curve") or [])}


# --------------------------------------------------------------------------------------------------------------
# the controller (one per process)
# --------------------------------------------------------------------------------------------------------------
class SweepController:
    """Thread-safe state of the one sweep that may run at a time. Module-level functions wrap the singleton."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._bus: Any = None
        self._loop: Any = None
        self._data_dir: Optional[Path] = None
        self._thread: Optional[threading.Thread] = None
        self._pause_event = threading.Event()
        self._stop_event = threading.Event()
        self._sweep_id: Optional[str] = None
        self._running = False
        self._done = 0
        self._total = 0
        self._t_runs: Optional[float] = None        # perf_counter when the first run was dispatched
        self._paused_since: Optional[float] = None
        self._paused_total = 0.0
        self._current: dict[str, str] = {}
        self._last_error: Optional[str] = None
        self._pending: list[dict[str, Any]] = []     # run_done payloads waiting for the throttle
        self._last_run_done = 0.0
        self._flush_timer: Optional[threading.Timer] = None
        self._config: dict[str, Any] = {}

    # ---- wiring ----
    def bind(self, bus: Any, loop: Any, data_dir: Optional[str | Path] = None) -> None:
        """Give the controller the EventBus, the asyncio loop it lives on and (optionally) the data directory."""
        with self._lock:
            self._bus = bus
            self._loop = loop
            self._data_dir = Path(data_dir) if data_dir is not None else None

    def _publish(self, payload: dict[str, Any]) -> None:
        bus, loop = self._bus, self._loop
        if bus is None:
            log.debug("research: no bus bound, dropping %s", payload.get("event"))
            return
        try:
            if loop is not None:
                loop.call_soon_threadsafe(bus.publish_nowait, TOPIC, payload)
            else:
                bus.publish_nowait(TOPIC, payload)
        except RuntimeError as e:   # loop closed
            log.debug("research: publish skipped (%s)", e)

    # ---- public API ----
    def start_sweep(self, grid: str = "default", runs: int = 200, days: int = 120, scenarios: str | Sequence[str] = "sim,stress",
                    jobs: Optional[int] = None, *, seed: int = 0, warmup_days: int = DEFAULT_WARMUP_DAYS,
                    fleet_size: int = DEFAULT_FLEET_SIZE, sim_seeds: int = DEFAULT_SIM_SEEDS) -> str:
        """Start a sweep in a background daemon thread and return its ``sweep_id``.

        Raises ``RuntimeError`` if a sweep is already running (two sweeps would append to the same ``runs.jsonl``)
        and ``ValueError`` for an unknown grid or scenario kind (checked before the thread starts).
        """
        if grid not in sweeps.GRIDS:
            raise ValueError(f"unknown grid {grid!r}; choose from {sorted(sweeps.GRIDS)}")
        kinds = [k.strip() for k in (scenarios.split(",") if isinstance(scenarios, str) else scenarios) if k.strip()]
        if not kinds:
            raise ValueError("at least one scenario kind is required")
        build_scenarios(kinds, days=1)      # validates the kinds (raises ValueError); cheap, builds nothing
        with self._lock:
            if self._running:
                raise RuntimeError(f"a sweep is already running ({self._sweep_id})")
            sweep_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(2)
            self._sweep_id = sweep_id
            self._running = True
            self._done = 0
            self._total = 0
            self._t_runs = None
            self._paused_since = None
            self._paused_total = 0.0
            self._current = {}
            self._last_error = None
            self._pending = []
            self._last_run_done = 0.0
            self._pause_event.clear()
            self._stop_event.clear()
            self._config = {"grid": grid, "runs": int(runs), "days": int(days), "scenarios": kinds,
                            "jobs": int(jobs) if jobs else None, "seed": int(seed), "warmup_days": int(warmup_days),
                            "fleet_size": int(fleet_size), "sim_seeds": int(sim_seeds)}
            self._thread = threading.Thread(target=self._worker, args=(sweep_id, dict(self._config)),
                                            name=f"research-sweep-{sweep_id}", daemon=True)
            self._thread.start()
        log.info("research: sweep %s started (%s)", sweep_id, self._config)
        return sweep_id

    def pause(self, paused: bool) -> dict[str, Any]:
        """Pause (no new runs dispatched, finished work kept) or resume the running sweep. Returns :func:`status`."""
        with self._lock:
            if self._running:
                was = self._pause_event.is_set()
                if paused and not was:
                    self._pause_event.set()
                    self._paused_since = time.perf_counter()
                    self._flush_pending()
                    self._publish(self._event("paused"))
                elif not paused and was:
                    self._pause_event.clear()
                    if self._paused_since is not None:
                        self._paused_total += time.perf_counter() - self._paused_since
                    self._paused_since = None
                    self._publish(self._event("resumed"))
            return self.status()

    def stop(self) -> dict[str, Any]:
        """Stop the running sweep: terminate the pool, keep what finished, rebuild the knowledge files."""
        with self._lock:
            if self._running:
                self._stop_event.set()
                self._pause_event.clear()       # a paused sweep must wake up to notice the stop
            return self.status()

    def status(self) -> dict[str, Any]:
        with self._lock:
            rate, eta = self._rate_eta()
            return {
                "running": bool(self._running),
                "paused": bool(self._running and self._pause_event.is_set()),
                "sweep_id": self._sweep_id,
                "done": int(self._done),
                "total": int(self._total),
                "rate_per_min": rate,
                "eta_s": eta,
                "current": list(self._current.values()),
                "last_error": self._last_error,
            }

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Block until the sweep thread ends (tests / scripts). True if it ended."""
        t = self._thread
        if t is None:
            return True
        t.join(timeout)
        return not t.is_alive()

    # ---- internals ----
    def _rate_eta(self) -> tuple[Optional[float], Optional[float]]:
        if self._t_runs is None or self._done <= 0:
            return None, None
        now = time.perf_counter()
        paused = self._paused_total + ((now - self._paused_since) if self._paused_since is not None else 0.0)
        active = max(1e-6, now - self._t_runs - paused)
        rate = self._done / active
        eta = (self._total - self._done) / rate if rate > 0 and self._total > self._done else 0.0
        return round(rate * 60.0, 2), round(eta, 1)

    def _event(self, name: str, **extra: Any) -> dict[str, Any]:
        d = {"event": name, "sweep_id": self._sweep_id, "done": int(self._done), "total": int(self._total)}
        d.update(extra)
        return d

    def _on_dispatch(self, info: Mapping[str, Any]) -> None:
        with self._lock:
            if self._t_runs is None:
                self._t_runs = time.perf_counter()
            self._total = int(info.get("total", self._total) or self._total)
            self._current[str(info.get("run_id"))] = describe_run(info.get("scenario") or {}, info.get("params") or {})

    def _on_run(self, rec: Mapping[str, Any]) -> None:
        with self._lock:
            self._done += 1
            self._current.pop(str(rec.get("run_id")), None)
            self._pending.append(_run_payload(rec))
            self._maybe_flush()

    def _maybe_flush(self) -> None:
        """Publish pending run_done payloads now if the throttle allows, else arm a timer for the remainder."""
        now = time.monotonic()
        wait = RUN_DONE_MIN_INTERVAL - (now - self._last_run_done)
        if wait <= 0:
            self._flush_pending()
        elif self._flush_timer is None:
            t = threading.Timer(wait, self._timer_flush)
            t.daemon = True
            self._flush_timer = t
            t.start()

    def _timer_flush(self) -> None:
        with self._lock:
            self._flush_timer = None
            self._flush_pending()

    def _flush_pending(self) -> None:
        if self._flush_timer is not None:
            self._flush_timer.cancel()
            self._flush_timer = None
        if not self._pending:
            return
        batch, self._pending = self._pending, []
        rate, eta = self._rate_eta()
        payload = self._event("run_done", rate_per_min=rate, eta_s=eta, **batch[0])
        if len(batch) > 1:
            payload["runs"] = batch[1:]
        self._last_run_done = time.monotonic()
        self._publish(payload)

    def _finish(self, event: str, **extra: Any) -> None:
        with self._lock:
            self._flush_pending()
            self._current = {}
            self._running = False
            self._pause_event.clear()
            payload = self._event(event, **extra)
        self._publish(payload)

    def _worker(self, sweep_id: str, cfg: dict[str, Any]) -> None:
        data_dir = self._data_dir
        try:
            # plan + first frame (cached, so the sweep reuses it) -> sweep_started with the benchmark curve
            scs, _notes = build_scenarios(cfg["scenarios"], days=cfg["days"], seed=cfg["seed"], sim_seeds=cfg["sim_seeds"],
                                          warmup_days=cfg["warmup_days"], fleet_size=cfg["fleet_size"],
                                          main_db=main_db_path(data_dir))
            total = sweeps.plan_runs(cfg["runs"], len(scs))[1] if scs else 0
            bench: list[list[Any]] = []
            if scs:
                frame = load_frame(materialize(scs[0], research_dir(data_dir) / "cache"))
                bench = benchmark_curve(frame, cfg["days"])
            with self._lock:
                self._total = total
            self._publish({"event": "sweep_started", "sweep_id": sweep_id, "total": total, "grid": cfg["grid"],
                           "days": cfg["days"], "scenarios": list(cfg["scenarios"]), "benchmark": bench})
            if self._stop_event.is_set():
                knowledge.build(data_dir)
                self._finish("stopped")
                return
            summary = sweeps.run_sweep(grid=cfg["grid"], runs=cfg["runs"], scenarios=cfg["scenarios"], days=cfg["days"],
                                       seed=cfg["seed"], jobs=cfg["jobs"], data_dir=data_dir, warmup_days=cfg["warmup_days"],
                                       fleet_size=cfg["fleet_size"], sim_seeds=cfg["sim_seeds"], progress=None,
                                       on_run=self._on_run, on_dispatch=self._on_dispatch,
                                       pause_event=self._pause_event, stop_event=self._stop_event)
            if not summary.get("ok"):
                msg = "; ".join(summary.get("notes") or ["no scenarios could be built"])
                with self._lock:
                    self._last_error = msg
                self._publish({"event": "error", "sweep_id": sweep_id, "message": msg})
                self._finish("finished")
                return
            knowledge.build(data_dir)       # BRIEF.md reflects what finished (also after a stop)
            self._finish("stopped" if summary.get("stopped") else "finished",
                         rule_violations=int(summary.get("rule_violations", 0)))
        except Exception as e:  # noqa: BLE001
            log.exception("research: sweep %s failed", sweep_id)
            msg = f"{type(e).__name__}: {e}"
            with self._lock:
                self._last_error = msg
            self._publish({"event": "error", "sweep_id": sweep_id, "message": msg})
            try:
                knowledge.build(data_dir)
            except Exception:  # noqa: BLE001
                log.exception("research: knowledge build after failure also failed")
            self._finish("finished")

    # ---- knowledge passthrough ----
    def summary(self) -> dict[str, Any]:
        return knowledge.summary(self._data_dir)

    def recent_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        return knowledge.recent_runs(limit=limit, data_dir=self._data_dir)


controller = SweepController()


# --------------------------------------------------------------------------------------------------------------
# module-level API (the names api_research.py imports)
# --------------------------------------------------------------------------------------------------------------
def bind(bus: Any, loop: Any, data_dir: Optional[str | Path] = None) -> None:
    """Bind the EventBus + its loop (and optionally the data dir). Call once at app start-up."""
    controller.bind(bus, loop, data_dir)


def start_sweep(grid: str = "default", runs: int = 200, days: int = 120, scenarios: str | Sequence[str] = "sim,stress",
                jobs: Optional[int] = None, **kw: Any) -> str:
    """Start a sweep in the background; returns ``sweep_id``. ``RuntimeError`` if one is already running."""
    return controller.start_sweep(grid=grid, runs=runs, days=days, scenarios=scenarios, jobs=jobs, **kw)


def pause(paused: bool) -> dict[str, Any]:
    return controller.pause(bool(paused))


def stop() -> dict[str, Any]:
    return controller.stop()


def status() -> dict[str, Any]:
    return controller.status()


def summary() -> dict[str, Any]:
    """``knowledge.summary()`` for ``GET /api/research/summary``."""
    return controller.summary()


def recent_runs(limit: int = 100) -> list[dict[str, Any]]:
    """``knowledge.recent_runs(limit)`` for ``GET /api/research/runs``."""
    return controller.recent_runs(limit)


__all__ = ["TOPIC", "CURVE_POINTS", "RUN_DONE_MIN_INTERVAL", "SweepController", "controller", "bind", "start_sweep",
           "pause", "stop", "status", "summary", "recent_runs", "downsample", "benchmark_curve", "params_subset",
           "describe_run"]
