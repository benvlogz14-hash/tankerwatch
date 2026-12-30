"""Parameter sweeps: grid x scenarios -> ``data/research/runs.jsonl``.

Each run evaluates one parameter point on one scenario frame with :func:`research_backtest`, a walk-forward
backtest that reuses the live signal (:func:`tankerwatch.analytics.signals.signal_from_frame`, computed every
day from data strictly before that day, exactly as :func:`tankerwatch.analytics.signals.backtest_frame` does)
but replaces its ``clamp(value, -1, 1)`` position rule with the Addendum 3 trading rules:

* **R1/R2** cash instrument only, long-only: the traded instrument is a USO proxy priced at
  ``WTI close x USO_PER_WTI``, less :data:`ROLL_COST` a year (see :func:`fund_price`); a bearish/neutral signal means *sell to cash and wait*. Whole shares,
  no margin: a buy never spends more cash than there is.
* **R3** whole-account ceiling: gross exposure <= ``max_gross_pct`` x equity (grid values <= 1.0, hard-clamped);
  a price move above the ceiling is sold down ("trim") on the next day before anything else.
* **R4** equity can never go negative by construction; it is still checked every day.
* **R5** stale feed (close unchanged for :data:`STALE_DAYS` days, or missing) => no new entry.
* **R6** costs: 0.1 % fee + half-spread on every fill; benchmark = buy-and-hold the same USO proxy.

Every rule is re-checked after every day and any breach is counted in ``rule_violations`` (must be 0).
Runs are deterministic given the scenario seed, so re-running a sweep reproduces the same metrics.

Multiprocessing uses the ``spawn`` context and only top-level functions (:func:`run_one`,
:func:`tankerwatch.research.scenarios.materialize_task`), so it works on Windows too.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import logging
import math
import multiprocessing as mp
import os
import queue
import random
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence, TextIO

import numpy as np
import pandas as pd

from ..analytics.signals import DEFAULT_WEIGHTS, FEATURES, signal_from_frame
from ..config import ROOT, settings
from . import LAST_SWEEP_JSON, RUNS_FILE, main_db_path, research_dir
from .scenarios import (DEFAULT_FLEET_SIZE, DEFAULT_SIM_SEEDS, DEFAULT_WARMUP_DAYS, Scenario, build_scenarios, load_frame,
                        materialize, materialize_task, scenario_from_dict)

log = logging.getLogger(__name__)

# ---- Addendum 3 constants ------------------------------------------------------------------------------------
INSTRUMENT = "USO"
USO_PER_WTI = 1.1              # fixed proxy ratio: USO ~ 1.1 x WTI (post-2020 reverse split; WTI 70 -> USO ~77), as in the simulator
ROLL_COST = 0.088              # a year: how far a WTI futures fund fell behind the WTI price, Apr 2006 - Apr 2024 (results/blind). An average:
#                                single years ran from about -50 % to +17 %, and before 2006 the fund was often ahead
FEE_PCT = 0.001                # 0.1 % of notional per fill (R6)
SPREAD_PCT = 0.0005            # half-spread paid on every fill (buy above / sell below the close)
STALE_DAYS = 3                 # R5: close unchanged for this many consecutive days => stale feed
STARTING_CASH = 100_000.0
MAX_GROSS_HARD_CAP = 1.0       # R3: never above 100 % of equity
BUY_COST = (1.0 + SPREAD_PCT) * (1.0 + FEE_PCT) - 1.0     # cash spent per $1 of shares bought, beyond the $1
SELL_COST = 1.0 - (1.0 - SPREAD_PCT) * (1.0 - FEE_PCT)    # cash lost per $1 of shares sold
TRADING_DAYS_PER_YEAR = 252
PROGRESS_EVERY = 10

# ---- grids ----------------------------------------------------------------------------------------------------
#: Named weight vectors (the "+/-" part of the sweep: signs flip in some profiles).
WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "default": dict(DEFAULT_WEIGHTS),
    "supply_heavy": {"supply_on_water": -0.5, "floating_storage": -0.3, "loadings": -0.2, "discharges": 0.05,
                     "jet_fuel": 0.05, "momentum": 0.1},
    "storage_heavy": {"supply_on_water": -0.2, "floating_storage": -0.5, "loadings": -0.1, "discharges": 0.1,
                      "jet_fuel": 0.1, "momentum": 0.2},
    "momentum_heavy": {"supply_on_water": -0.2, "floating_storage": -0.15, "loadings": -0.1, "discharges": 0.05,
                       "jet_fuel": 0.05, "momentum": 0.5},
    "no_momentum": {"supply_on_water": -0.4, "floating_storage": -0.3, "loadings": -0.2, "discharges": 0.1,
                    "jet_fuel": 0.1, "momentum": 0.0},
    "flipped_supply": {"supply_on_water": 0.35, "floating_storage": 0.25, "loadings": 0.2, "discharges": -0.1,
                       "jet_fuel": 0.1, "momentum": 0.2},
    "contrarian_momentum": {"supply_on_water": -0.35, "floating_storage": -0.25, "loadings": -0.2, "discharges": 0.1,
                            "jet_fuel": 0.1, "momentum": -0.2},
    "equal": {f: (-1.0 if f in ("supply_on_water", "floating_storage", "loadings") else 1.0) / 6.0 for f in FEATURES},
}

GRIDS: dict[str, dict[str, list[Any]]] = {
    "default": {
        "weights_profile": ["default", "supply_heavy", "storage_heavy", "momentum_heavy", "no_momentum",
                            "flipped_supply", "contrarian_momentum", "equal"],
        "lookback_days": [20, 30, 45, 60],
        "entry_threshold": [0.1, 0.25, 0.5],
        "exit_threshold": [-0.25, 0.0, 0.1],
        "hold_min_days": [0, 3, 7],
        "max_gross_pct": [0.5, 0.75, 1.0],
        "sizing": ["binary", "scaled"],
    },
    "wide": {
        "weights_profile": ["default", "supply_heavy", "storage_heavy", "momentum_heavy", "no_momentum",
                            "flipped_supply", "contrarian_momentum", "equal"],
        "lookback_days": [15, 20, 30, 45, 60, 90],
        "entry_threshold": [0.05, 0.1, 0.25, 0.4, 0.5, 0.75],
        "exit_threshold": [-0.5, -0.25, -0.1, 0.0, 0.1, 0.25],
        "hold_min_days": [0, 1, 3, 5, 7, 14],
        "max_gross_pct": [0.25, 0.5, 0.75, 1.0],
        "sizing": ["binary", "scaled"],
    },
}
DEFAULT_RUNS = 200
PARAM_KEYS = ("weights_profile", "lookback_days", "entry_threshold", "exit_threshold", "hold_min_days",
              "max_gross_pct", "sizing")


def _finite(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def valid_params(p: Mapping[str, Any]) -> bool:
    """Grid constraints: hysteresis (exit < entry) and the R3 hard cap."""
    return float(p["exit_threshold"]) < float(p["entry_threshold"]) and 0.0 < float(p["max_gross_pct"]) <= MAX_GROSS_HARD_CAP


def enumerate_grid(grid: str | Mapping[str, Sequence[Any]] = "default") -> list[dict[str, Any]]:
    """Every valid parameter point of a named (or explicit) grid, in a deterministic order."""
    g = GRIDS[grid] if isinstance(grid, str) else dict(grid)
    keys = list(g.keys())
    out = []
    for combo in itertools.product(*(g[k] for k in keys)):
        p = dict(zip(keys, combo))
        if valid_params(p):
            out.append(p)
    return out


def sample_params(grid: str | Mapping[str, Sequence[Any]], n: int, seed: int = 0) -> list[dict[str, Any]]:
    """``n`` distinct parameter points sampled from the grid with ``random.Random(seed)`` (all of it if n >= size)."""
    points = enumerate_grid(grid)
    n = max(1, int(n))
    if n >= len(points):
        return points
    return random.Random(int(seed)).sample(points, n)


def canonical_params(p: Mapping[str, Any]) -> str:
    return json.dumps({k: p[k] for k in sorted(p)}, sort_keys=True, separators=(",", ":"), default=str)


def weights_for(params: Mapping[str, Any]) -> dict[str, float]:
    if "weights" in params and isinstance(params["weights"], Mapping):
        return {k: _finite(v) for k, v in params["weights"].items()}
    return dict(WEIGHT_PROFILES[str(params.get("weights_profile", "default"))])


# --------------------------------------------------------------------------------------------------------------
# the constrained walk-forward backtest
# --------------------------------------------------------------------------------------------------------------
def stale_mask(close: pd.Series, stale_days: int = STALE_DAYS) -> pd.Series:
    """True where the close is missing or has been unchanged for ``stale_days`` consecutive days (R5)."""
    vals = close.to_numpy(dtype=float)
    out = np.zeros(len(vals), dtype=bool)
    run = 0
    for i in range(len(vals)):
        if not math.isfinite(vals[i]):
            out[i] = True
            run = 0
            continue
        if i > 0 and math.isfinite(vals[i - 1]) and abs(vals[i] - vals[i - 1]) < 1e-12:
            run += 1
        else:
            run = 0
        out[i] = run >= stale_days
    return pd.Series(out, index=close.index)


def fund_price(wti: float, day: pd.Timestamp, start: pd.Timestamp) -> float:
    """USO proxy on ``day``: the WTI close less the cost of the monthly contract switch, spread evenly since ``start``."""
    return float(wti) * USO_PER_WTI * math.exp(-ROLL_COST * (day - start).total_seconds() / (365.25 * 86400))


def research_backtest(frame: pd.DataFrame, params: Mapping[str, Any], days: int,
                      starting_cash: float = STARTING_CASH) -> dict[str, Any]:
    """Addendum-3-constrained walk-forward backtest of one parameter point on one scenario frame (pure).

    Returns ``{"metrics": {...}, "rule_violations": int, "violations": [...], "equity_curve": [[ts, eq], ...],
    "window": {...}, "orders": int}``. See the module docstring for the rules applied.
    """
    weights = weights_for(params)
    lookback = max(10, int(params.get("lookback_days", 60)))
    entry = float(params.get("entry_threshold", 0.25))
    exit_ = float(params.get("exit_threshold", 0.0))
    hold_min = max(0, int(params.get("hold_min_days", 0)))
    cap = min(MAX_GROSS_HARD_CAP, max(0.0, float(params.get("max_gross_pct", 1.0))))
    sizing = str(params.get("sizing", "binary"))

    if frame.empty or "close" not in frame.columns or len(frame.index) < 2:
        return _empty_result(starting_cash, "frame has fewer than 2 rows")
    idx = frame.index
    days = max(1, int(days))
    eval_idx = idx[-days:] if days < len(idx) else idx[1:]
    stale = stale_mask(frame["close"])
    closes = frame["close"]

    cash = float(starting_cash)
    shares = 0
    cost_basis = 0.0
    entry_day: Optional[pd.Timestamp] = None
    last_price: Optional[float] = None
    equity_curve: list[list[Any]] = []
    daily_returns: list[float] = []
    exposures: list[float] = []
    violations: list[dict[str, Any]] = []
    orders = trims = buys = sells = 0
    round_trips = round_trip_wins = 0
    day_active = day_wins = 0
    prev_equity = float(starting_cash)
    bh_shares: Optional[int] = None
    bh_cash = float(starting_cash)
    peak = float(starting_cash)
    max_dd = 0.0

    def fill_buy(n: int, px: float) -> float:
        notional = n * px * (1.0 + SPREAD_PCT)
        return notional + notional * FEE_PCT

    def fill_sell(n: int, px: float) -> float:
        proceeds = n * px * (1.0 - SPREAD_PCT)
        return proceeds - proceeds * FEE_PCT

    for t in eval_idx:
        wti = closes.loc[t]
        price_known = isinstance(wti, (int, float, np.floating)) and math.isfinite(float(wti)) and float(wti) > 0
        price = fund_price(wti, t, eval_idx[0]) if price_known else last_price
        is_stale = bool(stale.loc[t]) or price is None
        if price is None:
            equity_curve.append([t.isoformat(), prev_equity])
            daily_returns.append(0.0)
            exposures.append(0.0)
            continue
        last_price = price

        # benchmark: buy and hold from the first evaluation day
        if bh_shares is None:
            bh_shares = int(bh_cash // (price * (1.0 + SPREAD_PCT) * (1.0 + FEE_PCT)))
            bh_cash -= fill_buy(bh_shares, price)

        # R3 trim: a price move pushed exposure above the ceiling -> sell down before anything else
        equity = cash + shares * price
        if shares > 0 and shares * price > cap * equity + 1e-6:
            # sell n so that (shares-n)*price <= cap * (equity - n*price*SELL_COST): the fee shrinks equity too
            n = int(math.ceil((shares * price - cap * equity) / (price * (1.0 - cap * SELL_COST)) - 1e-9))
            n = min(shares, max(1, n))
            if n > 0:
                proceeds = fill_sell(n, price)
                cash += proceeds
                if n == shares and proceeds > cost_basis:
                    round_trip_wins += 1          # the trim closed the position: score the win like an exit
                cost_basis -= cost_basis * (n / shares) if shares else 0.0
                shares -= n
                orders += 1
                trims += 1
                sells += 1
                if shares == 0:
                    round_trips += 1
                    entry_day = None

        # signal from history strictly before t (no look-ahead)
        hist = frame.loc[idx < t]
        sig = signal_from_frame(hist, weights, lookback_days=lookback)
        value = _finite(sig["value"])
        equity = cash + shares * price

        # exit: bearish/neutral -> sell to cash (R2), honouring the minimum hold
        if shares > 0 and value < exit_:
            held = (t - entry_day).days if entry_day is not None else hold_min
            if held >= hold_min:
                proceeds = fill_sell(shares, price)
                cash += proceeds
                round_trips += 1
                if proceeds > cost_basis:
                    round_trip_wins += 1
                shares = 0
                cost_basis = 0.0
                entry_day = None
                orders += 1
                sells += 1

        # entry / scale-up: bullish and the feed is fresh (R5)
        if value > entry and not is_stale:
            frac = cap if sizing == "binary" else cap * min(1.0, max(0.0, value))
            equity = cash + shares * price
            # buy n so that (shares+n)*price <= frac * (equity - n*price*BUY_COST) after the fill's costs
            room = frac * equity - shares * price
            n_target = int(math.floor(room / (price * (1.0 + frac * BUY_COST)) + 1e-9)) if room > 0 else 0
            affordable = int(math.floor(cash / (price * (1.0 + BUY_COST))))
            n = min(n_target, affordable)
            if n > 0:
                cost = fill_buy(n, price)
                cash -= cost
                cost_basis += cost
                if shares == 0:
                    entry_day = t
                shares += n
                orders += 1
                buys += 1
        # (value > entry while is_stale: R5 says no new trade on a stale feed, so nothing happens)

        # ---- rule checks (every day) ----
        equity = cash + shares * price
        gross = shares * price
        if cash < -1e-6:
            violations.append({"day": t.isoformat(), "rule": "R1", "why": f"cash negative {cash:.2f}"})
        if shares < 0:
            violations.append({"day": t.isoformat(), "rule": "R1/R2", "why": f"short position {shares}"})
        if gross > equity + 1e-6:
            violations.append({"day": t.isoformat(), "rule": "R1", "why": f"gross {gross:.2f} > equity {equity:.2f}"})
        if gross > cap * equity + 1e-6:
            violations.append({"day": t.isoformat(), "rule": "R3", "why": f"gross {gross:.2f} > cap {cap:.2f} x equity {equity:.2f}"})
        if equity <= 0:
            violations.append({"day": t.isoformat(), "rule": "R4", "why": f"equity {equity:.2f} <= 0"})
        if is_stale and shares > 0 and entry_day == t:
            violations.append({"day": t.isoformat(), "rule": "R5", "why": "entered on a stale feed"})

        # ---- bookkeeping ----
        r = equity / prev_equity - 1.0 if prev_equity > 0 else 0.0
        daily_returns.append(_finite(r))
        if shares > 0:
            day_active += 1
            if r > 0:
                day_wins += 1
        exposures.append(gross / equity if equity > 0 else 0.0)
        peak = max(peak, equity)
        max_dd = max(max_dd, 1.0 - equity / peak if peak > 0 else 0.0)
        equity_curve.append([t.isoformat(), round(equity, 2)])
        prev_equity = equity

    final_equity = prev_equity
    bh_final = bh_cash + (bh_shares or 0) * (last_price or 0.0)
    arr = np.asarray(daily_returns, dtype=float)
    std = float(arr.std(ddof=1)) if len(arr) > 1 else 0.0
    sharpe = float(arr.mean() / std * math.sqrt(TRADING_DAYS_PER_YEAR)) if std > 1e-12 else 0.0
    total_return = final_equity / starting_cash - 1.0
    bh_return = bh_final / starting_cash - 1.0
    metrics = {
        "total_return": round(_finite(total_return), 6),
        "max_drawdown": round(_finite(max_dd), 6),
        "sharpe": round(_finite(sharpe), 4),
        "hit_rate": round(_finite(round_trip_wins / round_trips) if round_trips else 0.0, 4),
        "day_hit_rate": round(_finite(day_wins / day_active) if day_active else 0.0, 4),
        "n_trades": int(orders),
        "round_trips": int(round_trips),
        "buys": int(buys),
        "sells": int(sells),
        "trims": int(trims),
        "exposure": round(_finite(float(np.mean(exposures))) if exposures else 0.0, 4),
        "benchmark_return": round(_finite(bh_return), 6),
        "vs_benchmark": round(_finite(total_return - bh_return), 6),
        "final_equity": round(_finite(final_equity, starting_cash), 2),
        "min_equity": round(min((e[1] for e in equity_curve), default=starting_cash), 2),
        "n_days": int(len(equity_curve)),
        "stale_days": int(stale.loc[eval_idx].sum()),
    }
    window = {"start": eval_idx[0].isoformat(), "end": eval_idx[-1].isoformat(), "days": int(len(eval_idx)),
              "history_days": int(len(idx))}
    return {"metrics": metrics, "rule_violations": len(violations), "violations": violations[:20],
            "equity_curve": equity_curve, "window": window, "orders": orders,
            "costs": {"fee_pct": FEE_PCT, "spread_pct": SPREAD_PCT, "instrument": INSTRUMENT, "uso_per_wti": USO_PER_WTI,
                      "roll_cost": ROLL_COST}}


def _empty_result(starting_cash: float, why: str) -> dict[str, Any]:
    metrics = {k: 0.0 for k in ("total_return", "max_drawdown", "sharpe", "hit_rate", "day_hit_rate", "exposure",
                                 "benchmark_return", "vs_benchmark")}
    metrics.update({"n_trades": 0, "round_trips": 0, "buys": 0, "sells": 0, "trims": 0, "final_equity": starting_cash,
                    "min_equity": starting_cash, "n_days": 0, "stale_days": 0})
    return {"metrics": metrics, "rule_violations": 0, "violations": [], "equity_curve": [], "orders": 0,
            "window": {"start": None, "end": None, "days": 0, "history_days": 0, "note": why},
            "costs": {"fee_pct": FEE_PCT, "spread_pct": SPREAD_PCT, "instrument": INSTRUMENT, "uso_per_wti": USO_PER_WTI,
                      "roll_cost": ROLL_COST}}


# --------------------------------------------------------------------------------------------------------------
# runs
# --------------------------------------------------------------------------------------------------------------
def git_sha() -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT), capture_output=True, text=True,
                             timeout=5, check=False)
        sha = out.stdout.strip()
        return sha or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def run_id_for(scenario_id: str, params: Mapping[str, Any], days: int) -> str:
    return hashlib.sha1(f"{scenario_id}|{canonical_params(params)}|{int(days)}".encode()).hexdigest()[:12]


def run_one(task: Mapping[str, Any]) -> dict[str, Any]:
    """Worker entry point (top-level for ``spawn``): one parameter point on one cached scenario frame.

    ``task`` = ``{"scenario": Scenario.to_dict(), "frame_path": str, "params": dict, "days": int, "git_sha": str}``.
    Returns the ``runs.jsonl`` record (without the equity curve). With ``task["with_curve"]`` true the record also
    carries ``"equity_curve"`` (``[[iso_day, equity], ...]``) for live progress consumers; :func:`run_sweep` strips it
    before writing the line, so the file format is unchanged.
    """
    sc = scenario_from_dict(task["scenario"])
    params = dict(task["params"])
    days = int(task["days"])
    frame = load_frame(task["frame_path"])
    t0 = time.perf_counter()
    res = research_backtest(frame, params, days)
    stored_params = dict(params)
    stored_params["weights"] = weights_for(params)
    rec = {
        "run_id": run_id_for(sc.id, params, days),
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_sha": task.get("git_sha", "unknown"),
        "scenario": {"id": sc.id, "kind": sc.kind, "name": sc.name, "seed": sc.seed, "stress": sc.stress, "note": sc.note},
        "seed": sc.seed,
        "params": stored_params,
        "window": res["window"],
        "metrics": res["metrics"],
        "rule_violations": int(res["rule_violations"]),
        "violations": res["violations"],
        "costs": res["costs"],
        "elapsed_s": round(time.perf_counter() - t0, 4),
    }
    if task.get("with_curve"):
        rec["equity_curve"] = res["equity_curve"]
    return rec


def _progress(stream: Optional[TextIO], done: int, total: int, t0: float) -> None:
    if stream is None:
        return
    el = time.perf_counter() - t0
    rate = done / el if el > 0 else 0.0
    eta = (total - done) / rate if rate > 0 else float("nan")
    print(f"research: {done}/{total} runs, {el:.1f}s elapsed, {rate:.1f} runs/s, eta {eta:.0f}s", file=stream, flush=True)


def plan_runs(runs: Optional[int], n_scenarios: int) -> tuple[int, int]:
    """``(n_points, total_runs)`` for a requested run count.

    ``runs`` is a minimum: ``ceil(runs / n_scenarios)`` parameter points are sampled and each is evaluated on every
    scenario, so the total is rounded up to a multiple of ``n_scenarios`` (no point ever sees only some scenarios).
    ``None`` means :data:`DEFAULT_RUNS`; anything below 1 means 1 (so ``--runs 0`` is one point, not 200 runs).
    """
    wanted = DEFAULT_RUNS if runs is None else max(1, int(runs))
    n_scenarios = max(1, int(n_scenarios))
    n_points = max(1, math.ceil(wanted / n_scenarios))
    return n_points, n_points * n_scenarios


def run_sweep(grid: str = "default", runs: Optional[int] = None, scenarios: str | Iterable[str] = "sim,stress,bootstrap",
              days: int = 120, seed: int = 0, jobs: Optional[int] = None, data_dir: Optional[str | Path] = None,
              warmup_days: int = DEFAULT_WARMUP_DAYS, fleet_size: int = DEFAULT_FLEET_SIZE,
              sim_seeds: int = DEFAULT_SIM_SEEDS, progress: Optional[TextIO] = sys.stderr,
              on_run: Optional[Callable[[dict[str, Any]], None]] = None,
              on_dispatch: Optional[Callable[[dict[str, Any]], None]] = None,
              pause_event: Optional[threading.Event] = None,
              stop_event: Optional[threading.Event] = None) -> dict[str, Any]:
    """Run a sweep and append one JSON line per run to ``data/research/runs.jsonl``. Returns a summary dict.

    ``runs`` (default :data:`DEFAULT_RUNS`) is the *minimum* number of runs: ``ceil(runs / n_scenarios)`` parameter
    points are sampled from the grid with ``seed`` and every point is evaluated on every scenario, so the total is
    rounded up to a multiple of the scenario count (see :func:`plan_runs`).
    ``jobs`` defaults to ``os.cpu_count()``; ``jobs == 1`` runs inline (no pool).

    Live-control hooks (all optional, used by :mod:`tankerwatch.research.control`):

    * ``on_run(record)`` is called in the calling thread for every finished run with the ``runs.jsonl`` record plus
      an ``"equity_curve"`` key (``[[iso_day, equity], ...]``, not written to the file). Exceptions are logged.
    * ``on_dispatch(task)`` is called just before a run is handed to a worker (or run inline) with
      ``{"run_id", "scenario", "params", "days", "index", "total"}``.
    * while ``pause_event`` is set no new run is dispatched; runs already in flight finish and are recorded.
    * once ``stop_event`` is set no new run is dispatched, the pool is **terminated** (in-flight runs are lost),
      records already appended stay in ``runs.jsonl`` and the summary carries ``"stopped": True``.
    """
    t0 = time.perf_counter()
    out_dir = research_dir(data_dir)
    cache_dir = out_dir / "cache"
    kinds = [k.strip() for k in (scenarios.split(",") if isinstance(scenarios, str) else scenarios) if k.strip()]
    scs, notes = build_scenarios(kinds, days=int(days), seed=int(seed), sim_seeds=int(sim_seeds),
                                 warmup_days=int(warmup_days), fleet_size=int(fleet_size), main_db=main_db_path(data_dir))
    if not scs:
        summary = {"ok": False, "runs": 0, "scenarios": [], "notes": notes + ["no scenarios could be built"],
                   "elapsed_s": round(time.perf_counter() - t0, 2), "runs_file": str(out_dir / RUNS_FILE)}
        (out_dir / LAST_SWEEP_JSON).write_text(json.dumps(summary, indent=2))
        return summary
    n_points, total_runs = plan_runs(runs, len(scs))
    points = sample_params(grid, n_points, seed=int(seed))
    jobs = int(jobs) if jobs else max(1, os.cpu_count() or 1)
    jobs = max(1, min(jobs, max(1, total_runs)))
    sha = git_sha()

    # 1. materialise every scenario frame once (in the pool when it is worth it)
    if progress is not None:
        print(f"research: building {len(scs)} scenario frame(s) ({', '.join(s.name for s in scs)}) ...", file=progress, flush=True)
    paths: dict[str, str] = {}
    ctx = mp.get_context("spawn")
    pool = ctx.Pool(jobs) if jobs > 1 else None
    stopped = False
    tasks: list[dict[str, Any]] = []
    try:
        if pool is not None and len(scs) > 1:
            # plain sims first so stress scenarios reuse the cached base instead of rebuilding it concurrently
            base = [s for s in scs if s.kind != "stress"]
            rest = [s for s in scs if s.kind == "stress"]
            for group in (base, rest):
                if group:
                    for sid, p in pool.map(materialize_task, [(s.to_dict(), str(cache_dir)) for s in group]):
                        paths[sid] = p
        else:
            for s in scs:
                paths[s.id] = str(materialize(s, cache_dir))

        # 2. runs
        tasks = [{"scenario": s.to_dict(), "frame_path": paths[s.id], "params": p, "days": int(days), "git_sha": sha,
                  "with_curve": on_run is not None}
                 for p, s in itertools.product(points, scs)]
        runs_path = out_dir / RUNS_FILE
        done = 0
        violations = 0
        by_kind: dict[str, int] = {}
        t_runs = time.perf_counter()

        def _stop_requested() -> bool:
            return stop_event is not None and stop_event.is_set()

        def _paused() -> bool:
            return pause_event is not None and pause_event.is_set()

        def _dispatching(i: int) -> None:
            if on_dispatch is None:
                return
            task = tasks[i]
            try:
                on_dispatch({"run_id": run_id_for(task["scenario"]["id"], task["params"], task["days"]),
                             "scenario": task["scenario"], "params": task["params"], "days": task["days"],
                             "index": i, "total": len(tasks)})
            except Exception:  # noqa: BLE001
                log.exception("research: on_dispatch hook failed")

        with open(runs_path, "a", encoding="utf-8", buffering=1) as fh:   # line-buffered: whole records only

            def _record(rec: dict[str, Any]) -> None:
                nonlocal done, violations
                line = {k: v for k, v in rec.items() if k != "equity_curve"}
                fh.write(json.dumps(line, separators=(",", ":"), default=str) + "\n")
                done += 1
                violations += int(rec["rule_violations"])
                by_kind[rec["scenario"]["kind"]] = by_kind.get(rec["scenario"]["kind"], 0) + 1
                if on_run is not None:
                    try:
                        on_run(rec)
                    except Exception:  # noqa: BLE001
                        log.exception("research: on_run hook failed")
                if done % PROGRESS_EVERY == 0 or done == len(tasks):
                    _progress(progress, done, len(tasks), t_runs)

            if pool is not None:
                # bounded in-flight dispatch (instead of imap_unordered, which queues everything at once) so that
                # pause really stops new work and stop leaves at most ``2 x jobs`` runs unfinished
                results: queue.Queue = queue.Queue()
                max_inflight = max(1, jobs * 2)
                inflight = 0
                nxt = 0
                while True:
                    if not _stop_requested() and not _paused():
                        while nxt < len(tasks) and inflight < max_inflight:
                            _dispatching(nxt)
                            pool.apply_async(run_one, (tasks[nxt],), callback=results.put, error_callback=results.put)
                            nxt += 1
                            inflight += 1
                    # collect whatever has finished (never block when we are about to stop)
                    try:
                        res = results.get(timeout=0.0 if _stop_requested() else 0.1)
                    except queue.Empty:
                        if inflight == 0:
                            if _stop_requested() or nxt >= len(tasks):
                                break
                            time.sleep(0.05)       # paused with nothing in flight
                        elif _stop_requested():
                            break                  # abandon in-flight runs: the pool is terminated below
                        continue
                    inflight -= 1
                    if isinstance(res, BaseException):
                        raise res
                    _record(res)
                    if inflight == 0 and nxt >= len(tasks):
                        break
                stopped = _stop_requested() and (nxt < len(tasks) or inflight > 0)
            else:
                for i, task in enumerate(tasks):
                    while _paused() and not _stop_requested():
                        time.sleep(0.05)
                    if _stop_requested():
                        stopped = True
                        break
                    _dispatching(i)
                    _record(run_one(task))
    except BaseException:
        stopped = True
        raise
    finally:
        if pool is not None:
            if stopped:
                pool.terminate()
            else:
                pool.close()
            pool.join()

    summary = {
        "ok": True, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "git_sha": sha, "grid": grid,
        "runs": done, "planned_runs": len(tasks), "stopped": bool(stopped), "param_points": len(points),
        "scenarios": [s.to_dict() for s in scs], "runs_by_kind": by_kind,
        "days": int(days), "warmup_days": int(warmup_days), "seed": int(seed), "jobs": jobs, "fleet_size": int(fleet_size),
        "rule_violations": violations, "notes": notes, "elapsed_s": round(time.perf_counter() - t0, 2),
        "runs_file": str(runs_path),
    }
    (out_dir / LAST_SWEEP_JSON).write_text(json.dumps(summary, indent=2, default=str))
    if progress is not None:
        what = "stopped" if stopped else "done"
        print(f"research: sweep {what}: {done}/{len(tasks)} runs, {violations} rule violations, {summary['elapsed_s']}s -> {runs_path}",
              file=progress, flush=True)
        for n in notes:
            print(f"research: note: {n}", file=progress, flush=True)
    return summary


def run_default(data_dir: Optional[str | Path] = None, progress: Optional[TextIO] = None) -> dict[str, Any]:
    """The nightly entry point: the default grid with ``research.runs`` runs (config, default 200), all cores.

    The scheduler calls ``research.sweeps.run_default()`` then ``research.knowledge.build()`` when
    ``research.nightly`` is true (hooks documented in ``docs/RESEARCH.md``; the config block is added by the
    integration agent, ``settings.get`` falls back to the defaults here).
    """
    runs = int(_finite(settings.get("research.runs"), DEFAULT_RUNS) or DEFAULT_RUNS)
    return run_sweep(grid="default", runs=runs, data_dir=data_dir, progress=progress)


__all__ = ["INSTRUMENT", "USO_PER_WTI", "ROLL_COST", "fund_price", "FEE_PCT", "SPREAD_PCT", "STALE_DAYS", "STARTING_CASH", "MAX_GROSS_HARD_CAP",
           "WEIGHT_PROFILES", "GRIDS", "DEFAULT_RUNS", "PARAM_KEYS", "valid_params", "enumerate_grid", "sample_params",
           "canonical_params", "weights_for", "stale_mask", "research_backtest", "git_sha", "run_id_for", "run_one",
           "plan_runs", "run_sweep", "run_default"]
