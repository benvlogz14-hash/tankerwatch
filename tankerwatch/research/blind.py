"""Blind test on real old prices: the bot is shown past oil prices as if they were arriving today.

    python -m tankerwatch.research.blind wti-daily.csv [--runs 50] [--cash 10] [--out result.json]

The examiner (this script) holds the whole price file. It cuts the newest part into back-to-back stretches, so no period
is picked or left out. For each stretch the trainer sees only the prices *before* it and picks the settings that did best
there; the bot then trades the stretch one day at a time. Real dates are replaced with made-up ones ending today, so
nothing in the frame tells the bot which years it is in. Every stretch is run once and every result is reported.

Three bots trade each stretch: "untrained" (the normal settings), "trained" (the best settings of the two years before) and
"memory", which learns recursively: when a stretch is over its real results go into a notebook, and the next stretch uses
the settings with the best total over the first training period and everything in the notebook so far.

Everything is saved in ``<data_dir>/research/blind/<time>.json`` (git-ignored): every score, trade count and daily balance.

The CSV has columns Date,Price (US EIA daily WTI spot, e.g. github.com/datasets/oil-prices). There is no ship history, so
only the price part of the signal is tested. Shares are fractional (1/10,000), otherwise $10 could not buy one.
"""
from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import research_dir
from .scenarios import _recompute_momentum
from .sweeps import research_backtest

FRACTION = 10_000            # one real share = 10,000 pieces
WARMUP, TRAIN = 90, 504      # days of history the signal needs; days the trainer learns from (two trading years)
UNTRAINED = {"weights_profile": "default", "lookback_days": 60, "entry_threshold": 0.25, "exit_threshold": 0.0,
             "hold_min_days": 0, "max_gross_pct": 1.0, "sizing": "binary"}
CHOICES = [{**UNTRAINED, "weights_profile": w, "lookback_days": lb, "entry_threshold": e, "exit_threshold": x}
           for w in ("default", "momentum_heavy", "contrarian_momentum") for lb in (20, 60) for e, x in ((0.1, 0.0), (0.25, 0.0), (0.25, -0.25))]


def blind_frame(prices: np.ndarray) -> pd.DataFrame:
    """Prices only, under made-up dates that end today; ship features are empty because no history exists."""
    from ..analytics.signals import FEATURES
    days = pd.date_range(end=pd.Timestamp(datetime.now(timezone.utc)).normalize(), periods=len(prices), freq="D")
    f = pd.DataFrame({"close": np.asarray(prices, float) / FRACTION}, index=days)
    f.loc[f["close"] <= 0, "close"] = np.nan          # April 2020: one day below zero, no fund could trade there
    for name in FEATURES:
        f[name] = np.nan
    return _recompute_momentum(f)


def one(task: tuple[int, np.ndarray, int, float]) -> dict[str, Any]:
    """Run one stretch. ``prices`` = warm-up + training days + the stretch itself."""
    i, prices, days, cash = task
    past = blind_frame(prices[:-days])                                # the trainer never receives the stretch
    scores = [research_backtest(past, p, TRAIN, cash)["metrics"]["total_return"] for p in CHOICES]
    best = CHOICES[int(np.argmax(scores))]
    frame = blind_frame(prices)
    every = [research_backtest(frame, p, days, cash) for p in CHOICES]     # all settings, kept for the notebook
    t, u = every[CHOICES.index(best)], every[CHOICES.index(UNTRAINED)]
    return {"run": i + 1, "trained": t["metrics"], "untrained": u["metrics"], "learned": best, "train_return": max(scores),
            "train_scores": scores, "every": [{"metrics": e["metrics"], "balance": [b for _, b in e["equity_curve"]]} for e in every],
            "violations": sum(e["rule_violations"] for e in every)}


def remember(out: list[dict[str, Any]]) -> None:
    """The recursive learner. Before stretch k it knows the first training scores and the results of stretches 1..k-1 only."""
    total = np.log1p(np.array(out[0]["train_scores"]))
    for r in out:
        k = int(np.argmax(total))
        r["memory_learned"], r["memory"] = CHOICES[k], r["every"][k]["metrics"]
        total = total + np.log1p([e["metrics"]["total_return"] for e in r["every"]])     # the stretch is over: write it down


def run(csv: str, runs: int = 50, cash: float = 10.0) -> dict[str, Any]:
    d = pd.read_csv(csv)
    p = d["Price"].to_numpy(float)
    days = (len(p) - WARMUP - TRAIN) // runs
    first = len(p) - runs * days
    tasks = [(i, p[first + i * days - WARMUP - TRAIN: first + (i + 1) * days], days, cash) for i in range(runs)]
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as ex:
        out = list(ex.map(one, tasks))
    remember(out)
    for r in out:                                                     # the examiner puts the real dates back
        a = first + (r["run"] - 1) * days
        r["from"], r["to"] = d["Date"][a], d["Date"][a + days - 1]
    return {"runs": out, "days_each": days, "cash": cash, "choices": CHOICES}


def main() -> None:
    a = argparse.ArgumentParser(); a.add_argument("csv"); a.add_argument("--runs", type=int, default=50)
    a.add_argument("--cash", type=float, default=10.0); a.add_argument("--out"); a = a.parse_args()
    r = run(a.csv, a.runs, a.cash)
    path = Path(a.out) if a.out else research_dir() / "blind" / f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(r))
    print("saved:", path)
    print(f"{a.runs} stretches of {r['days_each']} trading days, ${a.cash:g} each")
    print("from        to          trained  untrained   memory   just holding")
    for x in r["runs"]:
        print(x["from"], x["to"], *(f"{a.cash * (1 + v):9.2f}" for v in
              (x["trained"]["total_return"], x["untrained"]["total_return"], x["memory"]["total_return"], x["trained"]["benchmark_return"])))
    for k in ("trained", "untrained", "memory"):
        v = np.array([x[k]["total_return"] for x in r["runs"]]); h = np.array([x[k]["benchmark_return"] for x in r["runs"]])
        print(f"{k:9}: profit in {(v > 0).sum()}, beat holding in {(v > h).sum()}, middle result ${a.cash * (1 + np.median(v)):.2f}, "
              f"average ${a.cash * (1 + v.mean()):.2f}, best ${a.cash * (1 + v.max()):.2f}, worst ${a.cash * (1 + v.min()):.2f}, "
              f"rolled over ${a.cash * np.prod(1 + v):.2f}, holding: profit in {(h > 0).sum()}, average ${a.cash * (1 + h.mean()):.2f}, rolled ${a.cash * np.prod(1 + h):.2f}")
    print("rule violations:", sum(x["violations"] for x in r["runs"]), "| average trades:", np.mean([x["trained"]["n_trades"] for x in r["runs"]]))


if __name__ == "__main__":
    main()
