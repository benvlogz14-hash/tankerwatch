"""Jeffrey's recount of Donald's verdict.py, own code, and years up to 2026: how often does the Race's day-63 verdict pass a good rule, and how often a worthless one?
Passed = more money than holding AND better than at least 95 of 100 copies (the same days in and out, slid). Written without reading verdict.py.
python verdict_recount.py PST outside.json"""
import os
import re
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE + "/../calls"]
import calls as c

LENGTHS = (63, 126, 252, 504, 756, 1260)
COST = 0.0015
CRASHES = (("2008-07-01", "2009-06-30"), ("2014-10-01", "2016-06-30"), ("2020-01-01", "2020-12-31"))


def blind_positions():
    """Daily position of exactly the app's rule, as learned blind year by year."""
    days, _, part, first = c.daily(sys.argv[1], sys.argv[2])
    own = re.compile(r"\d+-step move|gap to|place in|wildness now")
    data = {}
    for k, (p, on, names) in days.items():
        keep = [i for i, n in enumerate(names) if own.match(n)]
        data[k] = (p, [on[i] for i in keep], [names[i] for i in keep])
    source = open(c.__file__).read().split("if __name__=='__main__'")[0]
    hook = "avoid.append(g_.sum());"
    assert source.count(hook) == 1
    source = source.replace(hook, hook + " KEEP[k]=pd.Series(po,p.index)[i:];")
    space = {"__file__": c.__file__, "__name__": "x", "KEEP": {}}
    exec(source, space)
    space["world"](data, {"week": 5}, part, first)
    return {k: (data[k][0], pos) for k, pos in space["KEEP"].items()}


def lead(pos, r):
    """Running lead on holding, in logs. pos may hold many copies as rows."""
    pos = np.atleast_2d(pos)
    trade = np.abs(np.diff(pos, axis=1, prepend=pos[:, :1]))
    gain = np.log1p(pos * r) - COST * trade - np.log1p(r)
    return np.concatenate([np.zeros((len(pos), 1)), np.cumsum(gain, axis=1)], axis=1)


def main():
    rng = np.random.default_rng(11)
    out = {}
    crash = {}
    for k, (p, pos) in blind_positions().items():
        r = p.pct_change().fillna(0).reindex(pos.index).to_numpy()
        w = pos.to_numpy()
        n = len(w)
        average = (p > p.rolling(100).mean()).astype(float).shift(2).fillna(0).reindex(pos.index).to_numpy()
        hit = np.zeros(n + 1)
        for a, b in CRASHES:
            hit[1:] += (pos.index >= a) & (pos.index <= b)
        hit = np.cumsum(hit)
        for name, base in (("week-ahead call", w), ("100-day average", average)):
            copies = lead(np.stack([np.roll(base, s) for s in rng.integers(60, n - 60, 100)]), r)
            tests = {name: lead(base, r)[0]}
            if name == "week-ahead call":
                for i, s in enumerate(rng.integers(60, n - 60, 30)):
                    tests[f"worthless {i}"] = lead(np.roll(base, s), r)[0]
            for L in LENGTHS:
                start = np.arange(0, n - L + 1, 5)
                other = copies[:, start + L] - copies[:, start]
                for t, line in tests.items():
                    mine = line[start + L] - line[start]
                    better = (other < mine - 1e-12).sum(0)
                    key = t.split(" ")[0] if t.startswith("worthless") else t
                    ok = (mine > 1e-12) & (better >= 95)
                    out.setdefault((key, L), []).append((ok.mean(), (mine > 1e-12).mean(), (np.abs(mine) <= 1e-12).mean()))
                    if key == "week-ahead call":
                        inside = hit[start + L] > hit[start]
                        crash.setdefault(L, []).append((ok[inside], ok[~inside]))
    for j, title in enumerate(("PASSES the verdict", "ahead of holding", "exactly like holding")):
        print("\n" + title + "\n" + " " * 18 + "".join(f"{L:8}" for L in LENGTHS) + "  trading days")
        for name in ("week-ahead call", "100-day average", "worthless"):
            print(f"{name:18}" + "".join(f"{np.mean([v[j] for v in out[name, L]]):8.1%}" for L in LENGTHS))
    print("\nweek-ahead call passes, stretch with a crash in it / without")
    for L in LENGTHS:
        a = np.concatenate([x[0] for x in crash[L]])
        b = np.concatenate([x[1] for x in crash[L]])
        print(f"  {L:5} days: {a.mean():6.1%} / {b.mean() if len(b) else float('nan'):6.1%}")


main()
