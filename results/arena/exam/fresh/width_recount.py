"""Jeffrey's recount of Donald's width.py, own code, not read first: how much sooner do 20 markets give a verdict than one?
Copies: the 100-day average's days in and out, slid by the same number of days in every market. "Truly good" = such a copy plus an even gain per year.
Passed = more money than holding and better than at least 95 of 100 other copies. The basket is set back to equal parts every day.
python width_recount.py PST"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE + "/../curve_world")
from world import load  # noqa: E402

LENGTHS = (63, 126, 252, 504, 1260)
COST = 0.0015
rng = np.random.default_rng(12)

r = pd.DataFrame({k: load(sys.argv[1], k).r for k in json.load(open(HERE + "/data/bets_all.json"))}).loc["1996":"2023"]
r = r.dropna(how="all").fillna(0)
price = (1 + r).cumprod()
inside = (price > price.rolling(100).mean()).astype(float).shift(2).iloc[252:].to_numpy()
r = r.iloc[252:].to_numpy()
n, markets = r.shape
hold = np.log1p(r)
hold_basket = np.log1p(r.mean(1))


def days_of(shift):
    w = np.roll(inside, shift, 0)
    return w * r - COST * np.abs(np.diff(w, axis=0, prepend=w[:1]))


def running(x):
    return np.concatenate([np.zeros((1,) + x.shape[1:]), np.cumsum(x, 0)])


others = [days_of(s) for s in rng.integers(60, n - 60, 100)]
other_basket = np.stack([running(np.log1p(o.mean(1)) - hold_basket) for o in others])
other_one = np.stack([running(np.log1p(o) - hold) for o in others])
result = {}
for s in rng.integers(60, n - 60, 40):
    base = days_of(s)
    for gain in (0, 0.05, 0.10):
        x = base + gain / 252
        basket = running(np.log1p(x.mean(1)) - hold_basket)
        one = running(np.log1p(x) - hold)
        for L in LENGTHS:
            a = np.arange(0, n - L + 1, 10)
            mine = basket[a + L] - basket[a]
            better = (other_basket[:, a + L] - other_basket[:, a] < mine - 1e-12).sum(0)
            result.setdefault(("basket", gain, L), []).append(((mine > 0) & (better >= 95)).mean())
            mine = one[a + L] - one[a]
            better = (other_one[:, a + L] - other_one[:, a] < mine - 1e-12).sum(0)
            result.setdefault(("one", gain, L), []).append(((mine > 0) & (better >= 95)).mean())
print(f"{markets} markets, {n} days")
print(" " * 34 + "".join(f"{L:8}" for L in LENGTHS) + "  trading days")
for kind, name in (("one", "one market"), ("basket", "basket of 20")):
    for gain in (0, 0.05, 0.10):
        print(f"{name + (', worthless' if not gain else f', truly good +{gain:.0%} a year'):34}" + "".join(f"{np.mean(result[kind, gain, L]):8.0%}" for L in LENGTHS))
