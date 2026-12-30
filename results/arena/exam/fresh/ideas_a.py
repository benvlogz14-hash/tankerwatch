"""Idea contest, Jeffrey's first two. Neither predicts the price of oil.
 A. IDLE CASH: while the rule is out of oil, the money earns the 13-week US Treasury bill rate (minus 0.1 % a year) instead of nothing.
 B. CALM SIZE: own less oil when it swings more than its own usual (past days only), never more than 100 %. The rest is idle cash.
Survives, fixed before the first run: more money AND a smaller worst fall than the plain week-ahead call in BOTH halves (1997-2011 and 2012-2026), average of the four oil markets.
These years were used before, so a survivor is a candidate for other markets, not a proof.
python ideas_a.py PST outside.json irx.json"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
space = {"__file__": HERE + "/verdict_recount.py", "__name__": "x"}
source = open(HERE + "/verdict_recount.py").read()
assert source.rstrip().endswith("main()")
exec(source.rstrip()[: -len("main()")], space)
COST = 0.0015


def bill_rate():
    result = json.load(open(sys.argv[3]))["chart"]["result"][0]
    days = pd.to_datetime(result["timestamp"], unit="s").normalize()
    rate = pd.Series(result["indicators"]["quote"][0]["close"], days, dtype=float)
    return rate.groupby(level=0).last().dropna() / 100


def account(pos, r, cash):
    trade = pos.diff().abs().fillna(0)
    day = pos * r + (1 - pos) * cash - COST * trade
    return (1 + day).cumprod()


def main():
    rate = bill_rate()
    rows = {}
    for k, (p, pos) in space["blind_positions"]().items():
        r = p.pct_change().reindex(pos.index).fillna(0)
        cash = (rate.reindex(pos.index.union(rate.index)).ffill().shift(1).reindex(pos.index).fillna(0) - 0.001).clip(lower=0) / 252
        swing = p.pct_change().rolling(20).std()
        usual = swing.expanding(250).median()
        # known at the close of day d, traded a day late: the same two-day step as every other rule here
        calm = (usual / swing).clip(upper=1).shift(2).reindex(pos.index).fillna(1)
        calm = (calm * 10).round() / 10
        hold = pos * 0 + 1
        cases = {
            "holding": (hold, 0 * cash),
            "week-ahead call": (pos, 0 * cash),
            "A  + idle cash": (pos, cash),
            "B  + calm size": (pos * calm, 0 * cash),
            "A+B": (pos * calm, cash),
            "only calm size + idle cash": (hold * calm, cash),
        }
        for name, (w, c) in cases.items():
            for part, a, b in (("1997-2011", "1997", "2011"), ("2012-2026", "2012", "2026"), ("all", "1997", "2026")):
                line = account(w.loc[a:b], r.loc[a:b], c.loc[a:b])
                fall = (1 - line / line.cummax()).max()
                gain = line.pct_change().fillna(0)
                rows.setdefault((name, part), []).append((1000 * line.iloc[-1], fall, gain.mean() / gain.std() * 252**0.5))
    mean = {key: np.mean(v, axis=0) for key, v in rows.items()}
    for part in ("1997-2011", "2012-2026", "all"):
        print(f"\n{part:30} $1,000 became   worst fall   steadiness")
        for name in cases:
            m = mean[name, part]
            print(f"  {name:28} {m[0]:10,.0f} {m[1]:12.0%} {m[2]:12.2f}")
    print()
    for name in ("A  + idle cash", "B  + calm size", "A+B"):
        ok = all(mean[name, q][0] > mean["week-ahead call", q][0] and mean[name, q][1] < mean["week-ahead call", q][1] for q in ("1997-2011", "2012-2026"))
        print(f"{name}: {'SURVIVES' if ok else 'does not survive'}")


main()
