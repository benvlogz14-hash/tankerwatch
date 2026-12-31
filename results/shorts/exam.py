"""The one run on the sealed years. python results/shorts/exam.py <open part> <sealed part> [first day]     every rule in final/ against the five marks of README.md"""
import sys, glob, json, pandas as pd; from pathlib import Path; from score import prices, rule, grade, peeks, trades, pot
A, B = prices(sys.argv[1]), prices(sys.argv[2]); start = sys.argv[3] if len(sys.argv) > 3 else "2021-12-31"; P = {t: pd.concat([A[t], B[t]]) if t in B else A[t] for t in A}; P = {t: p[~p.index.duplicated()] for t, p in P.items()}
for f in sorted(glob.glob(str(Path(__file__).parent / "final" / "*.py"))):
    m = rule(f); g = grade(P, m, n=2000, start=start); g["looks_ahead"] = peeks(P, m, 60); y, n = map(int, g["good_years"].split(" of "))
    marks = {"over 60 % right": g["right"] > .6, "earns, 99.5 % sure": g["sure_it_earns"] >= .995 and g["mean_pct"] > 0, "4 of 5 years": y >= 4, "fall under 20 %": g["worst_fall"] < .2, "50 trades": g["trades"] >= 50, "still earns with one more loss of the worst size ever": g["mean_with_it_pct"] > 0, "no looking ahead": g["looks_ahead"] == 0}
    print("\n" + m.NAME, json.dumps(g, default=str)); print("  ", marks, "->", "PASSED" if all(marks.values()) else "NOT PASSED")
    x = trades(P, m.signal(P), m.HOLD, start); x["leg"] = x.ticker.map(lambda t: "fear fund" if t.startswith("VIX") else "tankers" if t[:-1] in ("FRO", "DHT", "TNK", "STNG", "INSW") else "month end" if t[:-1] in ("SPY", "QQQ", "IWM", "TLT") else t)
    for part in ("leg", x.back.dt.year.rename("year")): print(x.groupby(part).gain.agg(trades="size", right=lambda g: round((g > 0).mean(), 3), mean_pct=lambda g: round(100 * g.mean(), 2), worst_pct=lambda g: round(100 * g.min(), 1)).to_string())
