"""The arena: traders write a rule on sealed data, the examiner scores it on days they have never seen.

    python -m tankerwatch.research.arena results/arena/train.csv my_rule.py        # practise: scores on the training days

A rule is a file with ``def wish(d)``: ``d`` is a DataFrame (one row per trading day, columns below) and it returns, for each
day, the share of the money wanted in the oil fund, 0 to 1. Row t may use rows up to t only; this is checked. The wish is
traded one day later, 0.15 % per dollar traded, never short, never borrowed.
Columns: ``price`` what an oil fund would have earned (starts at 100) · ``gap`` next month's price over this month's, minus 1
(above 0: the fund loses on each monthly switch) · ``<series>:surprise|level|month`` weekly US oil numbers, already compared
with what is usual for the season (0 = normal, 1 = clearly above); empty where a series did not exist yet.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .learner import daily


def load_rule(path: str | Path):
    spec = importlib.util.spec_from_file_location("rule_" + Path(path).stem, path); m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m); return m.wish


def wishes(rule, d: pd.DataFrame) -> np.ndarray:
    w = np.asarray(rule(d.copy()), float).reshape(-1)
    if len(w) != len(d):
        raise ValueError("wish must return one number per day")
    return np.clip(np.nan_to_num(w), 0, 1)


def peeks(rule, d: pd.DataFrame, w: np.ndarray, checks: int = 12, moves: int = 60) -> bool:
    """True if hiding later days changes an earlier wish. Cuts on evenly spread days and just before the biggest price moves."""
    big = np.argsort(-d["price"].pct_change().abs().fillna(0).to_numpy())[:moves]
    cuts = {int(c) for c in np.linspace(len(d) * 0.3, len(d) - 1, checks)} | {int(c) - k for c in big for k in (0, 1)}
    return any(not np.allclose(wishes(rule, d.iloc[:c]), w[:c], atol=1e-6) for c in sorted(cuts) if c > 30)


def exam(rule, d: pd.DataFrame, start: int = 750, tests: int = 100, luck: int = 500) -> dict[str, Any]:
    p = d["price"].to_numpy(float); ret = np.append(0, p[1:] / p[:-1] - 1); w = wishes(rule, d)
    size = (len(d) - start) // tests; a = len(d) - size * tests
    v, h = daily(w, ret)[a:], daily(np.ones(len(d)), ret)[a:]; sh = lambda x: float(x.mean() / (x.std() + 1e-12) * np.sqrt(252))  # noqa: E731
    per, ph = (np.prod(1 + x.reshape(tests, size), 1) - 1 for x in (v, h)); eq = np.cumprod(1 + v); mine = w[a - 2:]
    rng = np.random.default_rng(7); wrong = []
    for s in rng.integers(20, len(mine) - 20, luck):               # same rule, same amount of trading, wrong days
        x = w.copy(); x[a - 2:] = np.roll(mine, s); wrong.append(sh(daily(x, ret)[a:]))
    return {"tests": tests, "days_each": size, "in_profit": int((per > 0).sum()), "in_profit_holding": int((ph > 0).sum()), "tests_20pct": int((per >= .2).sum()),
            "ten_dollars": float(10 * eq[-1]), "ten_dollars_holding": float(10 * np.prod(1 + h)), "a_year": float(eq[-1] ** (252 / len(v)) - 1),
            "steadiness": sh(v), "steadiness_holding": sh(h), "worst_fall": float((1 - eq / np.maximum.accumulate(np.append(1, eq))[1:]).max()),
            "time_in_oil": float(w[a:].mean()), "beats_luck": float(np.mean(sh(v) > np.array(wrong))), "peeks": peeks(rule, d, w)}


def main() -> None:
    d = pd.read_csv(sys.argv[1], index_col=0)
    for f in sys.argv[2:]:
        r = exam(load_rule(f), d); print(Path(f).name, json.dumps({k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()}))


if __name__ == "__main__":
    main()
