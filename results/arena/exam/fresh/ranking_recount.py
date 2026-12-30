"""Jeffrey's own count of the ranking search. The plan was fixed by Donald on pull request 44 (30 December, 09:44 UTC) before anybody ran it.
20 markets, 1997-2010 and 2011-2023. Own the best 5 in equal parts, chosen on the last trading day of a month, in place two trading days later, 0.15 % cost per change. Never short, never borrowed.
Strength: gain over the past 252 days without the last 21. Slope: near price above far price per year, average of 21 days. Both: mean of the two ranks.
Copies: the whole table of scores slid by one number of days for all markets.
PASSED, in BOTH halves: more money than all 20 equally, and better than at least 95 of 100 copies. A study, not a trade.
python ranking_recount.py PST"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE + "/../curve_world")
from world import load  # noqa: E402

COST = 0.0015
HALVES = (("1997-2010", "1997", "2010"), ("2011-2023", "2011", "2023"))
rng = np.random.default_rng(13)

raw = {k: load(sys.argv[1], k) for k in json.load(open(HERE + "/data/bets_all.json"))}
r = pd.DataFrame({k: d.r for k, d in raw.items()}).sort_index()
alive = r.notna().rolling(10, min_periods=1).max().astype(bool)
r = r.fillna(0)
price = (1 + r).cumprod()
# far/near - 1 per year in the files: turn it round, so that high means near above far
slope = pd.DataFrame({k: -d.slope for k, d in raw.items()}).reindex(r.index).ffill(limit=10).rolling(21, min_periods=10).mean()
strength = (price.shift(21) / price.shift(252) - 1).where(alive.shift(252, fill_value=False))
slope = slope.where(alive)
scores = {"strength": strength, "slope": slope, "both": (strength.rank(axis=1) + slope.rank(axis=1)) / 2}
span = (r.index >= "1997") & (r.index <= "2023-12-31")
days = r.index[span]
gains = r[span].to_numpy()
last = np.flatnonzero(pd.Series(days.month).diff().shift(-1).ne(0).to_numpy())


def account(target_days, weights):
    """Daily gains of a basket that drifts between its monthly changes."""
    out = np.zeros(len(days))
    hold = np.zeros(gains.shape[1])
    change = dict(zip(target_days, weights))
    for i in range(len(days)):
        before = hold.sum() + (1 - hold.sum())
        new = hold * (1 + gains[i])
        total = before + (new - hold).sum()
        hold = new / total
        cost = 0.0
        if i in change:
            cost = COST * np.abs(change[i] - hold).sum()
            hold = change[i].copy()
        out[i] = total * (1 - cost) - 1
    return out


def best_five(table):
    rows = []
    for i in last:
        x = np.where(np.isnan(table[i]), -np.inf, table[i])
        w = np.zeros(len(x))
        chosen = [j for j in np.argsort(-x, kind="stable")[:5] if np.isfinite(x[j])]
        w[chosen] = 0.2
        rows.append(w)
    return account(last + 1, rows)   # after the close of the next day: earns from the second day on


def money(day, a, b):
    part = (days >= a) & (days <= b + "-12-31")
    line = np.cumprod(1 + day[part])
    return 1000 * line[-1], (1 - line / np.maximum.accumulate(line)).max(), day[part].mean() / day[part].std() * 252**0.5


everyone = account(last + 1, [np.full(gains.shape[1], 1 / gains.shape[1])] * len(last))
for name, a, b in HALVES:
    m = money(everyone, a, b)
    print(f"all 20 equally  {name}: ${m[0]:,.0f} fall {m[1]:.0%} steadiness {m[2]:.2f}")
for rule, table in scores.items():
    table = table[span].to_numpy()
    mine = best_five(table)
    copies = [best_five(np.roll(table, s, 0)) for s in rng.integers(260, len(days) - 260, 100)]
    ok = True
    for name, a, b in HALVES:
        m, h = money(mine, a, b), money(everyone, a, b)
        beats = sum(money(c, a, b)[0] < m[0] for c in copies)
        ok &= m[0] > h[0] and beats >= 95
        print(f"{rule:9} {name}: ${m[0]:7,.0f} against {h[0]:,.0f}, fall {m[1]:.0%}, steadiness {m[2]:.2f}, beats {beats} of 100 copies")
    print(f"{rule:9} {'PASSED' if ok else 'not passed'}")
