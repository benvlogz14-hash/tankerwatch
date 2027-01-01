"""The search of WINNERS.md. python results/shocks/winners.py"""
import itertools, re, numpy as np, pandas as pd
from pathlib import Path
from shocks import prices, result
H = Path(__file__).resolve().parent; b = prices("BNO"); R = []
for l in (H / "result.txt").read_text().splitlines():
    m = re.match(r"(\d{4}-\d\d-\d\d) (.+?)\s+traffic\s+(\d+)%.*trade\s+([+-]?\d+\.\d)%", l)
    if m: R.append((pd.Timestamp(m[1]), m[2].split(" + "), int(m[3]), float(m[4])))
I = [b.index.searchsorted(r[0], "right") for r in R]; x = np.array([result(b, i, 5) for i in I])
assert len(R) == 67 and np.allclose(x * 100, [r[3] for r in R], atol=.06), "not the same trades"
c = b.close; vol = c.pct_change().rolling(20).std(); mid = vol.rolling(250).median(); avg = c.rolling(100).mean()
F = {f"at {k}": np.array([k in r[1] for r in R]) for k in ("Hormuz", "Suez", "Bab el-Mandeb", "Bosporus", "Panama")}
def both(a, z, v): F[a] = np.array(v, bool); F[z] = ~F[a]
both("traffic under half", "traffic over half", [r[2] < 50 for r in R]); both("oil up 5 days before", "oil down 5 days before", [c.iloc[i - 1] > c.iloc[i - 6] for i in I])
both("oil over 100-day average", "oil under 100-day average", [c.iloc[i - 1] > avg.iloc[i - 1] for i in I]); both("calm market", "wild market", [vol.iloc[i - 1] < mid.iloc[i - 1] for i in I])
both("several passages", "one passage", [len(r[1]) > 1 for r in R])
learn = np.array([r[0].year <= 2023 for r in R]); check = ~learn
def line(n, m): return f"{n:55s}" + " | ".join(f"{t} {(m & p).sum():2d} trades, win {np.mean(x[m & p] > 0) if (m & p).any() else 0:4.0%}, avg {x[m & p].mean() if (m & p).any() else 0:+.2%}" for t, p in (("learn", learn), ("check", check)))
print("winners against losers, all 67"); w = x > 0
for n, m in F.items(): print(f"  {n:28s} share of winners {m[w].mean():4.0%}, of losers {m[~w].mean():4.0%}")
S = dict(F) | {f"{p} + {q}": F[p] & F[q] for p, q in itertools.combinations(F, 2)}; S = {n: m for n, m in S.items() if (m & learn).sum() >= 8}
def best(y): return max(((np.mean(y[m[learn]] > 0), y[m[learn]].mean(), n) for n, m in S.items()))
print("\n" + line("all trades", np.ones(67, bool))); top = sorted(((np.mean(x[m & learn] > 0), x[m & learn].mean(), n) for n, m in S.items()), reverse=True); print(f"{len(S)} patterns tried; the best ten of the learning years")
for _, _, n in top[:10]: print(line(n, S[n]))
n = best(x[learn])[2]; m = S[n] & check; rng = np.random.default_rng(1); luck = np.mean([best(rng.permutation(x[learn]))[0] >= top[0][0] for _ in range(2000)])
print("\nTHE PICK:", n); print(line(n, S[n])); print(f"chance finds a win rate this high in {luck:.0%} of 2,000 shuffles")
print("VERDICT:", "PASSED" if m.sum() >= 8 and np.mean(x[m] > 0) >= .6 and x[m].mean() > max(0, x[check].mean()) else "NOT PASSED")
