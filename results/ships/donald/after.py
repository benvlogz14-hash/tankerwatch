"""After the exam, decides nothing: is the 67 % right way more than the official numbers alone would give, and how sure is the lead over the simple guesses?   python results/ships/donald/after.py"""
import sys, numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).parent; sys.path[:0] = [str(H.parent)]; import check; from berths import load
e = pd.read_csv(H / "eia.csv", parse_dates=["week"]).set_index("week"); f = "+".join(str(H.parent / f"tracks_{y}.csv.xz") for y in (2023, 2024, 2025))
q = check.year(e, f, "2023-02-03", "2025-12-26", check.moored(load()))["net_sea"]; o = e.sea - e.exports; a13 = o.shift(1).rolling(13).mean()
g = {"ships": q.ship, "last week's side again": (o.shift(1) - a13)[q.index], "the last 4 weeks' side": (o.shift(1).rolling(4).mean() - a13)[q.index], "last year's side": (o.shift(52) - a13)[q.index]}
print("right side of the 13-week average, 152 weeks: " + ", ".join(f"{k} {np.mean(np.sign(v) == np.sign(q.off)):.1%}" for k, v in g.items()))
ok = {k: (np.sign(v) == np.sign(q.off)).astype(float).to_numpy() for k, v in g.items()}; me = (q.ship - q.off).abs().to_numpy(); rng = np.random.default_rng(3); n = len(q); I = (rng.integers(0, n, (20000, n // 8 + 1))[:, :, None] + np.arange(8)).reshape(20000, -1)[:, :n] % n
best = "the last 4 weeks' side"; print(f"ships against '{best}': {np.mean(ok['ships'] - ok[best]):+.1%}, ahead in {np.mean((ok['ships'] - ok[best])[I].mean(1) > 0):.1%} of redrawn histories")
for k in q.columns[2:]: d = q[k].to_numpy() - me; print(f"miss smaller than {k:10} by {d.mean():4.0f} ({d.mean() / q[k].mean():.0%}), smaller in {np.mean(d[I].mean(1) > 0):.1%} of redrawn histories (runs of 8 weeks)")
X = pd.concat([pd.Series(1., q.index), (o.shift(1) - a13)[q.index], (o.shift(1).rolling(4).mean() - a13)[q.index]], axis=1); Z = pd.concat([X, q.ship], axis=1)
def out(X):                                                                        # learned on the weeks before only, from week 53 on
    return np.array([X.iloc[i].to_numpy() @ np.linalg.lstsq(X.iloc[:i].to_numpy(), q.off.iloc[:i].to_numpy(), rcond=None)[0] for i in range(52, n)])
y = q.off.to_numpy()[52:]; print(f"weeks 53 to 152, blend learned on the weeks before: official numbers alone miss {np.abs(out(X) - y).mean():.0f}, with the ships {np.abs(out(Z) - y).mean():.0f}, J3 as it is {me[52:].mean():.0f}, 13-week average {q.avg13[52:].mean():.0f}")
