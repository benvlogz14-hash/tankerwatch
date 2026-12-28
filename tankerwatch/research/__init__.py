"""TankerWatch research engine (SPEC.md Addendum 3).

Runs thousands of local, deterministic strategy simulations with **no network and no AI calls** and distils
what it learns into three files a Claude session can read in one go instead of re-running anything:

``data/research/runs.jsonl``     one JSON line per (parameter point x scenario) run
``data/research/knowledge.json`` aggregated: robust parameter regions, sensitivity tables, failures, history
``data/research/KNOWLEDGE.md``   the same, as dated human-readable sections
``data/research/BRIEF.md``       <= 2000 tokens, written for a Claude session ("do not re-run")

Modules
-------
:mod:`.scenarios`  seeded simulator fleets (``sim``), block-bootstrapped real prices (``bootstrap``) and injected
                   shocks (``stress``), each materialised once as a daily feature frame and cached.
:mod:`.sweeps`     parameter grid, the Addendum-3-constrained walk-forward backtest (cash USO proxy, long-only,
                   no leverage, whole-account cap, 0.1 % fee + spread), multiprocessing driver, ``runs.jsonl``.
:mod:`.knowledge`  aggregation into ``knowledge.json`` / ``KNOWLEDGE.md`` / ``BRIEF.md``.
:mod:`.report`     markdown renderers.
CLI: ``python -m tankerwatch.research {sweep,report,brief}`` (see :mod:`.__main__`).

``data/research/`` is git-ignored: the knowledge store stays on the founders' machines (the repo is public).
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..config import settings

RUNS_FILE = "runs.jsonl"
KNOWLEDGE_JSON = "knowledge.json"
KNOWLEDGE_MD = "KNOWLEDGE.md"
BRIEF_MD = "BRIEF.md"
LAST_SWEEP_JSON = "last_sweep.json"


def research_dir(data_dir: Optional[str | Path] = None) -> Path:
    """``<app.data_dir>/research`` (created on demand); ``data_dir`` overrides the configured data directory."""
    base = Path(data_dir) if data_dir is not None else Path(settings.get("app.data_dir"))
    out = base / "research"
    out.mkdir(parents=True, exist_ok=True)
    return out


def main_db_path(data_dir: Optional[str | Path] = None) -> Path:
    """Path of the SQLite file holding **real** prices (read-only source for bootstrap scenarios).

    One database per data mode (``docs/REPLAY.md``): real Yahoo/EIA closes live in ``tankerwatch-live.sqlite``,
    else ``tankerwatch-hybrid.sqlite``; the legacy single ``tankerwatch.sqlite`` is the last resort so an old
    layout still works. The simulation file is never used: simulated closes are not real prices.
    """
    base = Path(data_dir) if data_dir is not None else Path(settings.get("app.data_dir"))
    try:
        from ..db import db_path_for_mode
        candidates = [db_path_for_mode("live", base), db_path_for_mode("hybrid", base)]
    except Exception:  # noqa: BLE001 - db module optional at import time
        candidates = [base / "tankerwatch-live.sqlite", base / "tankerwatch-hybrid.sqlite"]
    for c in candidates:
        if c.exists():
            return c
    legacy = base / "tankerwatch.sqlite"
    return legacy if legacy.exists() else candidates[0]


__all__ = ["research_dir", "main_db_path", "RUNS_FILE", "KNOWLEDGE_JSON", "KNOWLEDGE_MD", "BRIEF_MD", "LAST_SWEEP_JSON"]
