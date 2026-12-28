"""CLI: ``python -m tankerwatch.research {sweep,report,brief}``.

    python -m tankerwatch.research sweep [--grid default|wide] [--runs N] [--scenarios sim,stress,bootstrap]
                                         [--days 120] [--seed S] [--jobs J] [--warmup 60] [--fleet 120] [--sim-seeds 2]
                                         [--data-dir PATH] [--no-report]
    python -m tankerwatch.research report [--data-dir PATH]
    python -m tankerwatch.research brief  [--data-dir PATH]

No network, no AI calls. Progress goes to stderr (one line per 10 runs); results to ``data/research/``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import BRIEF_MD, research_dir
from .scenarios import DEFAULT_FLEET_SIZE, DEFAULT_SIM_SEEDS, DEFAULT_WARMUP_DAYS, KINDS
from .sweeps import DEFAULT_RUNS, GRIDS


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m tankerwatch.research",
                                description="TankerWatch research engine: local parameter sweeps, zero AI tokens.")
    p.add_argument("--data-dir", default=None, help="override app.data_dir (research files go to <data-dir>/research)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("sweep", help="run a parameter sweep and append to data/research/runs.jsonl")
    s.add_argument("--grid", choices=sorted(GRIDS.keys()), default="default")
    s.add_argument("--runs", type=int, default=DEFAULT_RUNS, help=f"minimum total runs (default {DEFAULT_RUNS}), rounded up so every sampled parameter point "
                                                              "is evaluated on every scenario; sampled from the grid with --seed")
    s.add_argument("--scenarios", default="sim,stress,bootstrap", help=f"comma list of {','.join(KINDS)}")
    s.add_argument("--days", type=int, default=120, help="evaluation window in days (default 120)")
    s.add_argument("--seed", type=int, default=0, help="sampling + scenario seed (default 0)")
    s.add_argument("--jobs", type=int, default=None, help="worker processes (default: all cores; 1 = inline)")
    s.add_argument("--warmup", type=int, default=DEFAULT_WARMUP_DAYS, help="history days before the window")
    s.add_argument("--fleet", type=int, default=DEFAULT_FLEET_SIZE, help="simulated fleet size per scenario")
    s.add_argument("--sim-seeds", type=int, default=DEFAULT_SIM_SEEDS, help="number of simulated fleets")
    s.add_argument("--no-report", action="store_true", help="do not rebuild KNOWLEDGE.md/BRIEF.md after the sweep")

    sub.add_parser("report", help="aggregate runs.jsonl into knowledge.json, KNOWLEDGE.md and BRIEF.md")
    sub.add_parser("brief", help="print BRIEF.md")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = Path(args.data_dir) if args.data_dir else None
    if args.cmd == "sweep":
        from .knowledge import build
        from .sweeps import run_sweep

        summary = run_sweep(grid=args.grid, runs=args.runs, scenarios=args.scenarios, days=args.days, seed=args.seed,
                            jobs=args.jobs, data_dir=data_dir, warmup_days=args.warmup, fleet_size=args.fleet,
                            sim_seeds=args.sim_seeds, progress=sys.stderr)
        if not summary.get("ok"):
            print(json.dumps(summary, indent=2), file=sys.stderr)
            return 2
        if not args.no_report:
            k = build(data_dir)
            print(f"research: knowledge rebuilt from {k['counts']['runs']} runs -> {research_dir(data_dir)}", file=sys.stderr)
        print(json.dumps({k: v for k, v in summary.items() if k != "scenarios"}, indent=2, default=str))
        return 0 if summary.get("rule_violations", 0) == 0 else 3
    if args.cmd == "report":
        from .knowledge import build

        k = build(data_dir)
        print(json.dumps(k["summary"], indent=2, default=str))
        return 0
    if args.cmd == "brief":
        path = research_dir(data_dir) / BRIEF_MD
        if not path.exists():
            print("No BRIEF.md yet: run `python -m tankerwatch.research sweep` (or `report`).", file=sys.stderr)
            return 1
        sys.stdout.write(path.read_text(encoding="utf-8"))
        return 0
    return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
