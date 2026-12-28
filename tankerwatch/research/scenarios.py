"""Scenario generators for the research engine.

A *scenario* is a deterministic daily feature frame (the same 12-column frame
:func:`tankerwatch.analytics.signals.build_frame` produces for the live signal) that the sweep backtests
against. Three kinds:

``sim``        the offline simulator's history backfill (:meth:`SimulatorConnector.backfill`, reused directly,
               never the live loop) for ``warmup_days + days`` simulated days with a seed, written into a
               throw-away SQLite database built from :mod:`tankerwatch.db`'s schema, then read back as
               region_stats + CL=F closes + daily aircraft counts.
``bootstrap``  block bootstrap (block length ~10 days) of the *real* daily CL=F closes stored in the main
               database (any price row whose ``source`` is not ``simulator``). Skipped, with a note, while the
               database holds no real prices. Price-only: the ship-side features are NaN, so only the momentum
               feature can fire - this is the "price-side backtest over real prices" of rule R6.
``stress``     a ``sim`` scenario with an injected shock in the evaluation window: ``gap_down`` (one-day gap of
               10-30 %), ``vol_x3`` (daily volatility x3 for 20 days) or ``flat_feed`` (closes frozen for 15
               days = stale price feed). They exercise rules R3 (trim), R4 (never negative) and R5 (stale feed
               => no new trade).

Frames are materialised once per scenario id and cached as pickles under ``data/research/cache/`` so a sweep
of hundreds of runs builds each scenario exactly once. Everything is deterministic given the seed; the
simulated history ends at the fixed :data:`ANCHOR_END` so results do not depend on the wall clock.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

import numpy as np
import pandas as pd

from ..analytics.signals import FEATURES, UNDERLYING, build_frame
from ..db import Database
from ..models import PricePoint

log = logging.getLogger("tankerwatch.research.scenarios")

SCENARIO_VERSION = 1                                            # bump to invalidate cached frames
ANCHOR_END = datetime(2026, 12, 1, tzinfo=timezone.utc)         # fixed end of every simulated history
DEFAULT_FLEET_SIZE = 120
DEFAULT_AIRCRAFT = 40
DEFAULT_WARMUP_DAYS = 60       # history before the evaluation window (30-day flow windows + lookback)
DEFAULT_SIM_SEEDS = 2
BOOTSTRAP_BLOCK_DAYS = 10
BOOTSTRAP_MIN_REAL_CLOSES = 60
PRICE_SYMBOL = "CL=F"
MOMENTUM_WINDOW = 10           # must match analytics.signals.MOMENTUM_WINDOW
KINDS = ("sim", "bootstrap", "stress")
STRESS_KINDS = ("gap_down", "vol_x3", "flat_feed")
STRESS_PARAMS = {
    "gap_down": {"at_frac": 0.4, "gap_min": 0.10, "gap_max": 0.30},
    "vol_x3": {"at_frac": 0.3, "days": 20, "factor": 3.0},
    "flat_feed": {"at_frac": 0.5, "days": 15},
}


@dataclass(frozen=True)
class Scenario:
    """One deterministic data world. ``days`` is the evaluation window; the frame holds ``warmup_days`` more."""

    kind: str
    seed: int
    days: int
    warmup_days: int = DEFAULT_WARMUP_DAYS
    fleet_size: int = DEFAULT_FLEET_SIZE
    aircraft: int = DEFAULT_AIRCRAFT
    stress: Optional[str] = None
    note: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def name(self) -> str:
        if self.kind == "stress":
            return f"stress-{self.stress}-s{self.seed}"
        return f"{self.kind}-s{self.seed}"

    @property
    def id(self) -> str:
        bits = [f"v{SCENARIO_VERSION}", self.name, f"d{self.days}", f"w{self.warmup_days}"]
        if self.kind in ("sim", "stress"):
            bits.append(f"f{self.fleet_size}a{self.aircraft}")
        if self.kind == "bootstrap":
            bits.append(f"src{self.extra.get('source_digest', 'none')}")
        return "-".join(bits)

    @property
    def total_days(self) -> int:
        return int(self.days + self.warmup_days)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["name"] = self.name
        d["id"] = self.id
        return d


# --------------------------------------------------------------------------------------------------------------
# sim
# --------------------------------------------------------------------------------------------------------------
async def _sim_backfill_frame(seed: int, total_days: int, fleet_size: int, aircraft: int, workdir: Path) -> pd.DataFrame:
    from ..ingest.simulator import SimulatorConnector  # heavy import kept local (workers import lazily)

    db = await Database(workdir / f"scenario-{seed}.sqlite").connect()
    try:
        sim = SimulatorConnector(fleet_size=fleet_size, aircraft=aircraft, seed=seed)
        # This instance exists only to write history into its own file: it must not publish its (past-stamped,
        # different-world) price bars on the process bus, where the running bot would mark its USO position at
        # them and trip the drawdown kill switch when the sweep starts from the Simulation screen.
        sim.quiet = True
        await sim.backfill(db, days=total_days, end=ANCHOR_END)
        region_stats = await db.region_stats(limit=500_000)
        prices = await db.prices(PRICE_SYMBOL, limit=50_000)
        flights = await db.aircraft_count_history()
    finally:
        await db.close()
    frame = build_frame(region_stats, prices, flights)
    return frame.tail(total_days)


def sim_frame(seed: int, total_days: int, fleet_size: int = DEFAULT_FLEET_SIZE, aircraft: int = DEFAULT_AIRCRAFT,
              workdir: Optional[Path] = None) -> pd.DataFrame:
    """Run the simulator's history backfill into a temporary database and return the daily feature frame."""
    tmp = Path(tempfile.mkdtemp(prefix="tw-research-sim-", dir=str(workdir) if workdir else None))
    try:
        return asyncio.run(_sim_backfill_frame(seed, total_days, fleet_size, aircraft, tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------------------------------------------
# bootstrap (real prices)
# --------------------------------------------------------------------------------------------------------------
def real_daily_closes(db_path: Path, symbol: str = PRICE_SYMBOL) -> pd.Series:
    """Daily last close of ``symbol`` from the main DB, *excluding* simulator rows. Empty when none exist."""
    db_path = Path(db_path)
    if not db_path.exists():
        return pd.Series(dtype=float, name="close")
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = conn.execute("SELECT ts, close FROM prices WHERE symbol=? AND COALESCE(source,'')<>'simulator' "
                                "AND close IS NOT NULL ORDER BY ts", (symbol,)).fetchall()
        finally:
            conn.close()
    except sqlite3.Error as exc:  # noqa: BLE001
        log.warning("research: could not read real prices from %s: %s", db_path, exc)
        return pd.Series(dtype=float, name="close")
    if not rows:
        return pd.Series(dtype=float, name="close")
    idx = pd.to_datetime([r[0] for r in rows], utc=True)
    s = pd.Series([float(r[1]) for r in rows], index=idx).sort_index()
    daily = s.groupby(s.index.normalize()).last()
    daily.name = "close"
    return daily


def block_bootstrap(values: np.ndarray, n: int, block: int, rng: np.random.Generator) -> np.ndarray:
    """Resample ``n`` values from ``values`` as contiguous blocks of length ``block`` (circular)."""
    values = np.asarray(values, dtype=float)
    m = len(values)
    if m == 0 or n <= 0:
        return np.zeros(0)
    block = max(1, min(int(block), m))
    out: list[float] = []
    while len(out) < n:
        start = int(rng.integers(0, m))
        for k in range(block):
            out.append(values[(start + k) % m])
            if len(out) >= n:
                break
    return np.asarray(out[:n])


def bootstrap_frame(closes: pd.Series, seed: int, total_days: int, block: int = BOOTSTRAP_BLOCK_DAYS) -> pd.DataFrame:
    """Block-bootstrapped price path (log returns) ending at :data:`ANCHOR_END`, as a price-only feature frame."""
    closes = closes.dropna()
    rets = np.diff(np.log(closes.to_numpy(dtype=float)))
    rng = np.random.default_rng(seed)
    path_rets = block_bootstrap(rets, total_days - 1, block, rng)
    start = float(closes.iloc[int(rng.integers(0, len(closes)))])
    levels = start * np.exp(np.concatenate([[0.0], np.cumsum(path_rets)]))
    days = pd.date_range(end=ANCHOR_END, periods=total_days, freq="D", tz="UTC")
    prices = [PricePoint(symbol=PRICE_SYMBOL, ts=d.to_pydatetime(), open=float(p), high=float(p), low=float(p),
                         close=float(p), volume=None, source="bootstrap") for d, p in zip(days, levels)]
    return build_frame([], prices, []).tail(total_days)


# --------------------------------------------------------------------------------------------------------------
# stress
# --------------------------------------------------------------------------------------------------------------
def _recompute_momentum(frame: pd.DataFrame) -> pd.DataFrame:
    close = frame["close"]
    prev = close.shift(MOMENTUM_WINDOW)
    frame["momentum"] = ((close - prev) / prev.where(prev.abs() > 1e-9) * 100.0).replace([np.inf, -np.inf], np.nan)
    return frame


def apply_stress(frame: pd.DataFrame, kind: str, seed: int, eval_days: int) -> pd.DataFrame:
    """Inject a shock into the last ``eval_days`` closes of ``frame`` (copy) and recompute ``momentum``."""
    if kind not in STRESS_KINDS:
        raise ValueError(f"unknown stress kind {kind!r}; choose from {STRESS_KINDS}")
    out = frame.copy()
    n = len(out.index)
    eval_days = max(2, min(int(eval_days), n))
    start = n - eval_days
    close = out["close"].to_numpy(dtype=float).copy()
    rng = np.random.default_rng(seed * 1009 + {"gap_down": 1, "vol_x3": 2, "flat_feed": 3}[kind])
    p = STRESS_PARAMS[kind]
    at = start + int(p["at_frac"] * eval_days)
    at = min(max(at, start + 1), n - 2)
    if kind == "gap_down":
        gap = float(rng.uniform(p["gap_min"], p["gap_max"]))
        close[at:] *= (1.0 - gap)
    elif kind == "vol_x3":
        end = min(n, at + int(p["days"]))
        seg = close[at - 1:end]
        rets = np.diff(np.log(seg))
        if len(rets):
            amplified = rets.mean() + p["factor"] * (rets - rets.mean())
            new_seg = seg[0] * np.exp(np.cumsum(amplified))
            shift = new_seg[-1] / seg[-1]
            close[at:end] = new_seg
            close[end:] *= shift                       # the rest of the path continues from the new level
    elif kind == "flat_feed":
        end = min(n, at + int(p["days"]))
        close[at:end] = close[at - 1]                   # frozen feed; real path resumes afterwards (a gap)
    out["close"] = np.round(np.maximum(close, 1.0), 2)
    return _recompute_momentum(out)


# --------------------------------------------------------------------------------------------------------------
# building + caching
# --------------------------------------------------------------------------------------------------------------
def _digest(values: Iterable[float]) -> str:
    import hashlib

    h = hashlib.sha1()
    for v in values:
        h.update(f"{float(v):.4f};".encode())
    return h.hexdigest()[:8]


def build_scenarios(kinds: Iterable[str], days: int, seed: int = 0, sim_seeds: int = DEFAULT_SIM_SEEDS,
                    warmup_days: int = DEFAULT_WARMUP_DAYS, fleet_size: int = DEFAULT_FLEET_SIZE,
                    aircraft: int = DEFAULT_AIRCRAFT, main_db: Optional[Path] = None,
                    stress_kinds: Iterable[str] = STRESS_KINDS) -> tuple[list[Scenario], list[str]]:
    """Expand scenario kinds into concrete :class:`Scenario` objects. Returns ``(scenarios, notes)``.

    ``sim`` -> ``sim_seeds`` fleets seeded ``seed+1 .. seed+sim_seeds``; ``stress`` -> every stress kind on the
    first sim seed; ``bootstrap`` -> ``sim_seeds`` bootstrap paths when the main DB has >=
    :data:`BOOTSTRAP_MIN_REAL_CLOSES` real closes, else none plus a note explaining why.
    """
    kinds = [k.strip().lower() for k in kinds if k and k.strip()]
    unknown = [k for k in kinds if k not in KINDS]
    if unknown:
        raise ValueError(f"unknown scenario kind(s) {unknown}; choose from {KINDS}")
    out: list[Scenario] = []
    notes: list[str] = []
    seeds = [int(seed) + i + 1 for i in range(max(1, int(sim_seeds)))]
    if "sim" in kinds:
        out += [Scenario("sim", s, days, warmup_days, fleet_size, aircraft) for s in seeds]
    if "stress" in kinds:
        out += [Scenario("stress", seeds[0], days, warmup_days, fleet_size, aircraft, stress=k,
                         note=json.dumps(STRESS_PARAMS[k])) for k in stress_kinds]
    if "bootstrap" in kinds:
        closes = real_daily_closes(main_db) if main_db is not None else pd.Series(dtype=float)
        if len(closes) >= BOOTSTRAP_MIN_REAL_CLOSES:
            dig = _digest(closes.to_numpy())
            out += [Scenario("bootstrap", s, days, warmup_days, 0, 0,
                             note=f"block bootstrap ({BOOTSTRAP_BLOCK_DAYS}d blocks) of {len(closes)} real {PRICE_SYMBOL} closes",
                             extra={"source_digest": dig, "n_real_closes": int(len(closes)),
                                    "main_db": str(main_db)}) for s in seeds]
        else:
            notes.append(f"bootstrap scenarios skipped: the main database holds {len(closes)} real (non-simulator) "
                         f"{PRICE_SYMBOL} daily closes, {BOOTSTRAP_MIN_REAL_CLOSES} are needed. Run the live prices "
                         f"connector first; simulated prices are never bootstrapped.")
    return out, notes


def frame_path(scenario: Scenario, cache_dir: Path) -> Path:
    return Path(cache_dir) / f"{scenario.id}.pkl"


def build_frame_for(scenario: Scenario, workdir: Optional[Path] = None) -> pd.DataFrame:
    """Build the scenario's feature frame from scratch (no cache)."""
    if scenario.kind == "sim":
        return sim_frame(scenario.seed, scenario.total_days, scenario.fleet_size, scenario.aircraft, workdir)
    if scenario.kind == "stress":
        base = sim_frame(scenario.seed, scenario.total_days, scenario.fleet_size, scenario.aircraft, workdir)
        return apply_stress(base, scenario.stress or "gap_down", scenario.seed, scenario.days)
    if scenario.kind == "bootstrap":
        closes = real_daily_closes(Path(scenario.extra["main_db"]))
        if len(closes) < 2:
            raise RuntimeError("bootstrap scenario requested but the main database has no real prices")
        return bootstrap_frame(closes, scenario.seed, scenario.total_days)
    raise ValueError(f"unknown scenario kind {scenario.kind!r}")


def materialize(scenario: Scenario, cache_dir: Path) -> Path:
    """Build (or reuse) the cached frame pickle for ``scenario`` and return its path. Safe to call in a worker."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = frame_path(scenario, cache_dir)
    if path.exists():
        return path
    if scenario.kind == "stress":
        # share the base simulation with the plain sim scenario of the same seed
        base_sc = Scenario("sim", scenario.seed, scenario.days, scenario.warmup_days, scenario.fleet_size, scenario.aircraft)
        base_path = materialize(base_sc, cache_dir)
        frame = apply_stress(load_frame(base_path), scenario.stress or "gap_down", scenario.seed, scenario.days)
    else:
        frame = build_frame_for(scenario, workdir=cache_dir)
    tmp = path.with_suffix(f".{os.getpid()}.pkl.tmp")   # unique per worker: several may build the same base frame
    frame.to_pickle(tmp)
    tmp.replace(path)
    return path


def materialize_task(args: tuple) -> tuple[str, str]:
    """Pool-friendly wrapper: ``(scenario_dict, cache_dir) -> (scenario_id, frame_path)``."""
    sc_dict, cache_dir = args
    sc = scenario_from_dict(sc_dict)
    return sc.id, str(materialize(sc, Path(cache_dir)))


def scenario_from_dict(d: dict) -> Scenario:
    keys = {"kind", "seed", "days", "warmup_days", "fleet_size", "aircraft", "stress", "note", "extra"}
    return Scenario(**{k: v for k, v in d.items() if k in keys})


_FRAME_CACHE: dict[str, pd.DataFrame] = {}


def load_frame(path: Path | str) -> pd.DataFrame:
    """Load a cached frame (memoised per process so a worker reads each scenario once)."""
    key = str(path)
    f = _FRAME_CACHE.get(key)
    if f is None:
        f = pd.read_pickle(key)
        if len(_FRAME_CACHE) > 64:
            _FRAME_CACHE.clear()
        _FRAME_CACHE[key] = f
    return f


def frame_columns_ok(frame: pd.DataFrame) -> bool:
    return all(c in frame.columns for c in list(UNDERLYING) + list(FEATURES))


__all__ = ["Scenario", "KINDS", "STRESS_KINDS", "STRESS_PARAMS", "ANCHOR_END", "DEFAULT_FLEET_SIZE", "DEFAULT_WARMUP_DAYS",
           "DEFAULT_SIM_SEEDS", "BOOTSTRAP_BLOCK_DAYS", "BOOTSTRAP_MIN_REAL_CLOSES", "sim_frame", "real_daily_closes",
           "block_bootstrap", "bootstrap_frame", "apply_stress", "build_scenarios", "build_frame_for", "materialize",
           "materialize_task", "scenario_from_dict", "load_frame", "frame_path", "frame_columns_ok"]
