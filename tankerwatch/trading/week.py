"""The week-ahead call: hold oil, but step out for a week when a drop is called. Used by the Race only; it never trades.

200 rules for a rise and 200 for a drop vote on the fund's own past prices. They were learned once, from oil prices of 1987 to 28 December 2026
(``results/arena/exam/calls/freeze.py``), and are frozen in ``week_rules.json``, so nothing can be tuned while the live test runs.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

HOLD_DAYS, VOL = 5, 60


@lru_cache(1)
def rules() -> dict[str, Any]:
    return json.loads(Path(__file__).with_name("week_rules.json").read_text())


def _fact(l: pd.Series, r: pd.Series, s: pd.Series, kind: str, k: int) -> np.ndarray:
    if kind == "move":
        x = l.diff(k) / (s * np.sqrt(k))
    elif kind == "gap":
        x = (l - l.rolling(k).mean()) / (s * np.sqrt(k))
    elif kind == "place":
        hi, lo = l.rolling(k).max(), l.rolling(k).min(); x = 3 * (l - lo) / (hi - lo) - 1.5
    else:
        x = np.log(r.rolling(VOL // 6).std() / s) * 2
    return x.to_numpy(float)


def score(p: pd.Series) -> pd.Series:
    """Share of the rise rules that say yes, minus share of the drop rules. Every day uses only prices up to that day."""
    l = np.log(p.astype(float)); r = l.diff(); s = r.rolling(VOL, min_periods=VOL // 2).std(); seen: dict[tuple, np.ndarray] = {}

    def yes(f: list) -> np.ndarray:
        kind, k, side, line = f
        if (kind, k) not in seen:
            seen[kind, k] = _fact(l, r, s, kind, k)
        with np.errstate(invalid="ignore"):
            return seen[kind, k] > line if side == "over" else seen[kind, k] < line
    vote = [np.mean([yes(a) & yes(b) for a, b in rules()[w]], 0) for w in ("up", "down")]
    return pd.Series(vote[0] - vote[1], p.index)


def drop(p: pd.Series) -> pd.Series:
    """True on days when the rules call a drop within a week."""
    return score(p) < rules()["drop_line"]


def week_call(p: pd.Series) -> pd.Series:
    """Share to own: everything, less a fifth for each drop call of the last five trading days."""
    return 1 - drop(p).astype(float).rolling(HOLD_DAYS, min_periods=1).mean()
