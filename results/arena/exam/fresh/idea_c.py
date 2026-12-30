"""Idea contest C, the leaky fund: hold US oil or Brent, whichever loses less when it rolls to the next month (printed in the futures prices). Changed on the first trading day of a month, traded a day late.
Rival: half and half. Survives, fixed before the run: more money and no bigger worst fall than the rival in BOTH halves of the years both markets exist. Futures prices, not the funds themselves.
python idea_c.py PST"""
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "/../curve_world")
from world import load  # noqa: E402

a, b = load(sys.argv[1], "CRUDE_W"), load(sys.argv[1], "BRENT-LAST")
days = a.index.intersection(b.index)
a, b = a.loc[days], b.loc[days]
month = days.to_series().dt.month.diff().ne(0)
us = (a.slope < b.slope).astype(float).where(a.slope.notna() & b.slope.notna()).where(month).ffill().shift(2).fillna(0.5)
middle = days[len(days) // 2]
ok = True
for part in (slice(None, middle), slice(middle, None)):
    out = {}
    for name, w in (("less leaky", us), ("half and half", us * 0 + 0.5), ("US oil", us * 0 + 1), ("Brent", us * 0)):
        r = w * a.r + (1 - w) * b.r - 2 * 0.0015 * w.diff().abs().fillna(0)
        line = (1 + r.loc[part]).cumprod()
        out[name] = (1000 * line.iloc[-1], (1 - line / line.cummax()).max())
    print(line.index[0].date(), line.index[-1].date(), " | ".join(f"{n} ${m:,.0f} fall {f:.0%}" for n, (m, f) in out.items()))
    ok &= out["less leaky"][0] > out["half and half"][0] and out["less leaky"][1] <= out["half and half"][1]
print("C:", "SURVIVES" if ok else "does not survive")
