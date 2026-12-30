"""Idea contest: Donald's numbers 1 and 4, run by Jeffrey. Marks set by Donald on pull request 44 before the first run.
 1. HALF IN: always hold the same share, put back to it on the first trading day of each month. No forecast. Verdict on 50 % (30 and 70 % are only shown).
    Survives: on oil AND on the 20 other markets as one basket, in BOTH halves (1997-2011, 2012 to the end): at least as much money as holding, and a worst fall at least a third smaller.
 4. INSURE ONLY WHAT IS DEAR: the week-ahead call only while the price is above its own five-year average, else hold.
    Survives (mark by Jeffrey, before the run): more money and a smaller worst fall than the plain call in both halves.
Idle money earns nothing here. A basket is the average of accounts that each start with the same money.
python ideas_d.py PST outside.json"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
space = {"__file__": HERE + "/verdict_recount.py", "__name__": "x"}
source = open(HERE + "/verdict_recount.py").read()
exec(source.rstrip()[: -len("main()")], space)
sys.path.insert(0, HERE + "/../curve_world")
from world import load  # noqa: E402

COST = 0.0015
HALVES = (("1997-2011", "1997", "2011"), ("2012-end", "2012", "2026"))


def fixed_share(r, share):
    """Money over time; the oil part drifts within the month, then goes back to the share."""
    first = r.index.to_series().dt.month.diff().fillna(1).ne(0).to_numpy()
    oil, cash, line = 0.0, 1.0, []
    for x, new in zip(r.to_numpy(), first):
        oil *= 1 + x
        if new:
            total = oil + cash
            move = share * total - oil
            total -= abs(move) * COST
            oil, cash = share * total, (1 - share) * total
        line.append(oil + cash)
    return pd.Series(line, r.index)


def follow(pos, r):
    return (1 + pos * r - COST * pos.diff().abs().fillna(0)).cumprod()


def basket(lines):
    return pd.concat(lines, axis=1).sort_index().ffill().fillna(1).mean(axis=1)


def marks(line):
    return 1000 * line.iloc[-1], (1 - line / line.cummax()).max()


def main():
    oil = space["blind_positions"]()
    others = {k: load(sys.argv[1], k).r for k in json.load(open(HERE + "/data/bets_all.json"))}
    groups = {"oil (4 markets)": {k: p.pct_change().fillna(0) for k, (p, _) in oil.items()}, "20 other markets": others}
    survives = True
    print("1. HALF IN")
    for group, data in groups.items():
        for part, a, b in HALVES:
            cut = [r.loc[a:b] for r in data.values() if len(r.loc[a:b]) > 250]
            hold = marks(basket([(1 + r).cumprod() for r in cut]))
            print(f"  {group:18} {part:10} holding ${hold[0]:6,.0f} fall {hold[1]:4.0%}", end="")
            for share in (0.3, 0.5, 0.7):
                m = marks(basket([fixed_share(r, share) for r in cut]))
                print(f" | {share:.0%} in: ${m[0]:6,.0f} fall {m[1]:4.0%}", end="")
                if share == 0.5:
                    survives &= m[0] >= hold[0] and m[1] <= hold[1] * 2 / 3
            print()
    print("  1:", "SURVIVES" if survives else "does not survive")

    print("\n4. INSURE ONLY WHAT IS DEAR")
    survives = True
    for part, a, b in HALVES:
        lines = {"holding": [], "plain call": [], "only when dear": []}
        for p, pos in oil.values():
            r = p.pct_change().fillna(0).reindex(pos.index)
            # known at the close, traded a day late
            dear = (p > p.rolling(1260, min_periods=500).mean()).shift(2).reindex(pos.index).fillna(False).astype(bool)
            for name, w in (("holding", pos * 0 + 1), ("plain call", pos), ("only when dear", pos.where(dear, 1.0))):
                lines[name].append(follow(w.loc[a:b], r.loc[a:b]))
        m = {name: marks(basket(v)) for name, v in lines.items()}
        print(f"  {part:10}", " | ".join(f"{n} ${x[0]:,.0f} fall {x[1]:.0%}" for n, x in m.items()))
        survives &= m["only when dear"][0] > m["plain call"][0] and m["only when dear"][1] < m["plain call"][1]
    print("  4:", "SURVIVES" if survives else "does not survive")


main()
