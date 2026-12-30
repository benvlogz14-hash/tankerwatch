"""How good is the exam mark in PLAN.md? Only official numbers as first published (eia.csv), no ship and no price. 2023 and later are not used.
python results/ships/donald/mark.py"""
import numpy as np, pandas as pd
from pathlib import Path
d = pd.read_csv(Path(__file__).parent / "eia.csv", parse_dates=["week"]).set_index("week")[:"2022-12-31"]
rng = np.random.default_rng(1); W = 52; NAMES = ("imports", "sea", "exports", "net", "net_sea")
d["net_sea"] = d.sea - d.exports
def rivals(x): return pd.DataFrame(dict(actual=x, last=x.shift(1), year=x.shift(52), avg4=x.shift(1).rolling(4).mean(), avg13=x.shift(1).rolling(13).mean())).dropna()
miss = lambda a, b: float(np.mean(np.abs(a - b)))

print("1. AVERAGE MISS OF THE SIMPLE GUESSES, thousand barrels a day (2018-2021 | 2022)")
R = {k: rivals(d[k]) for k in NAMES}
for k, r in R.items(): print(f"{k:8}", " ".join(f"{c}: {miss(r[c][:'2021'], r.actual[:'2021']):4.0f} | {miss(r[c]['2022':], r.actual['2022':]):4.0f}  " for c in ("last", "year", "avg4", "avg13")))

print("\n2. A BLEND OF THE SAME PAST NUMBERS, weights fitted on 2018-2021, tried on 2022")
for k, r in R.items():
    X = lambda q: np.c_[np.ones(len(q)), q["last"], q.avg4, q.avg13, q.year]; a, b = r[:"2021"], r["2022":]
    w = np.linalg.lstsq(X(a), a.actual, rcond=None)[0]; print(f"{k:8} {miss(X(b) @ w, b.actual):4.0f}  against {min(miss(b[c], b.actual) for c in ('last', 'year', 'avg4')):4.0f} for the best of the plan's three")

print("\n3. HOW FAR SHIPS CAN GET. The swing around the 4-week average (standard deviation), 2018-2022")
off = pd.DataFrame({k: d[k] - d[k].shift(1).rolling(4).mean() for k in (*NAMES, "canada", "stocks")}).loc["2018":].dropna()
print("   ", " ".join(f"{k} {off[k].std():.0f}" for k in (*NAMES, "canada")))
print(f"    Ships that count the sea perfectly, Canada guessed: {np.corrcoef(off.sea, off.imports)[0,1]:.2f} right on imports, {np.corrcoef(off.net_sea, off.net)[0,1]:.2f} on net")

print("\n4. DOES IT REACH THE STOCKS NUMBER? Weekly change of commercial stocks and of net imports, 2018-2022")
s = d.stocks.diff()["2018":] / 7 * 1000; dev = lambda x: (x - x.shift(1).rolling(4).mean()).dropna()
j = pd.concat([dev(s), dev(d.net), dev(d.imports), dev(d.exports), dev(d.adjustment)], axis=1, sort=True, keys=["stocks", "net", "imports", "exports", "adjustment"]).dropna()
print("    moves with the stocks number:", " ".join(f"{k} {j.stocks.corr(j[k]):+.2f}" for k in j.columns[1:]))

print(f"\n5. HOW OFTEN DOES THE PLAN'S MARK LET THROUGH? {W} weeks, made-up ships, guess = 4-week average + share * ships")
def passes(k, right, need, share, who, N=400, C=300):
    r = R[k]; o = (r.actual - r.avg4).to_numpy(); sd = o.std(); two = ok = 0
    for _ in range(N):
        i = int(rng.integers(len(r) - W)); q = r.iloc[i:i + W]; e = o[i:i + W]
        ship = share * (right * e + np.sqrt(1 - right ** 2) * sd * rng.normal(size=W)); m = np.mean(np.abs(ship - e))
        if m < min(miss(q[c], q.actual) for c in who):
            two += 1; ok += np.mean([np.mean(np.abs(rng.permutation(ship) - e)) > m for _ in range(C)]) >= need
    return two / N, ok / N
for k in ("imports", "exports", "net"):
    for right in (0, .3, .5, .7):
        (a, b), (x, y) = (passes(k, right, .99, .5, who) for who in (("last", "year", "avg4"), ("last", "year", "avg4", "avg13")))
        print(f"{k:8} right to {right}: beats the three {a:4.0%}, passes {b:4.0%} | with the 13-week average as a fourth: beats {x:4.0%}, passes {y:4.0%}", flush=True)

print("\n6. FIRST PUBLISHED AGAINST TODAY'S PAGE (needs www.eia.gov)")
import re, urllib.request
for k, code in (("imports", "WCRIMUS2"), ("exports", "WCREXUS2")):
    page = urllib.request.urlopen(f"https://www.eia.gov/dnav/pet/hist/LeafHandler.ashx?n=PET&s={code}&f=W", timeout=60).read().decode("latin-1"); now = {}
    for y, row in re.findall(r"(\d{4})-[A-Z][a-z]{2}\s*</td>(.*?)</tr>", page, re.S):
        for m, dd, v in re.findall(r"(\d\d)/(\d\d)&nbsp;\s*</td>\s*<td[^>]*>\s*([\d,]+)&nbsp;", row): now[pd.Timestamp(int(y), int(m), int(dd))] = float(v.replace(",", ""))
    x = pd.concat([d[k], pd.Series(now)], axis=1).dropna(); g = (x.iloc[:, 0] - x.iloc[:, 1]).abs()
    print(f"{k:8} {len(x)} weeks, {int((g > 1).sum())} differ by more than 1, largest {g.max():.0f}:", ", ".join(f"{i:%Y-%m-%d} {v:.0f}" for i, v in g[g > 1].nlargest(6).items()))
