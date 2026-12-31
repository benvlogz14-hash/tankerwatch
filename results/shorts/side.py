"""Side lines to the exam, they decide nothing: late entry, dear tanker shares, trades of one leg on one day as one bet.   python side.py <open> <sealed> [first day]"""
import sys, glob, numpy as np, pandas as pd; from pathlib import Path; from score import prices, rule, trades, FEE
A, B = prices(sys.argv[1]), prices(sys.argv[2]); start = sys.argv[3] if len(sys.argv) > 3 else "2021-12-31"; P = {t: pd.concat([A[t], B[t]]) if t in B else A[t] for t in A}; T = ("FRO", "DHT", "TNK", "STNG", "INSW")
leg = lambda t: "fear" if t.startswith("VIX") else "tankers" if t[:-1] in T else "month"
for f in sorted(glob.glob(str(Path(__file__).parent / "final" / "*.py"))):
    m = rule(f); s = m.signal(P); x = trades(P, s, m.HOLD, start); say = lambda n, g: print(f"  {n:34} {len(g):4} right {(g > 0).mean():.1%} average {g.mean():+.2%} worst {g.min():+.1%}"); print(m.NAME); say("as graded", x.gain)
    say("one bet per leg and day", x.groupby([x.ticker.map(leg), "sold"]).gain.mean()); Q = {t: p.assign(open=p.close) for t, p in P.items()}; say("in at the next close", trades(Q, s, m.HOLD, start).gain)
    FEE.update({t: .10 for t in T}); say("tanker shares at 10 % a year", trades(P, s, m.HOLD, start).gain); [FEE.pop(t) for t in T]
