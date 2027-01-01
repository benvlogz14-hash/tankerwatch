"""Vetting results/shocks with own code, written from the words of README.md. python results/shocks/donald/vet.py <traffic csv: date,portname,n_tanker> [more copies of it]
The sources of the original data (ArcGIS, Yahoo) are blocked here, so: traffic from a copy saved in December 2026 (9 MB, not in the repo), prices only for USO 2019 to 2024 (ships/money/uso.csv)."""
import csv, re, sys
from datetime import date, timedelta
from pathlib import Path
import numpy as np
H = Path(__file__).resolve(); R = next(p for p in (H.parents[2], Path.cwd() / "results") if (p / "shocks/result.txt").exists()); one = timedelta(days=1)
NAMES = {"Strait of Hormuz": "Hormuz", "Malacca Strait": "Malacca", "Suez Canal": "Suez", "Bab el-Mandeb Strait": "Bab el-Mandeb", "Bosporus Strait": "Bosporus", "Panama Canal": "Panama"}
def traffic(f):
    s = {v: {} for v in NAMES.values()}
    for r in csv.DictReader(open(f)):
        if r["portname"] in NAMES: s[NAMES[r["portname"]]][date.fromisoformat(r["date"][:10])] = float(r["n_tanker"])
    return s
def shocks(s, gap=3):
    """two days at 60 % or less of the 56 days that ended `gap` days before the first of the two; the first in 30 days"""
    out, last = [], None
    for d in sorted(s):
        two, usual = [s.get(d - i * one) for i in (0, 1)], [s.get(d - (1 + gap + i) * one) for i in range(56)]
        if None in two or None in usual or sum(two) / 2 > .6 * sum(usual) / 56: continue
        if last is None or (d - last).days > 30: out.append(d); last = d
    return out
def nth(y, m, wd, n):                                               # n-th weekday of a month, -1 = the last
    d = [date(y, m, 1) + i * one for i in range(31)]; d = [x for x in d if x.month == m and x.weekday() == wd]; return d[n - 1 if n > 0 else n]
def easter(y):
    a, b, c = y % 19, y // 100, y % 100; h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30; l = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7; m = (a + 11 * h + 22 * l) // 451; q = h + l - 7 * m + 114; return date(y, q // 31, q % 31 + 1)
def closed(y):
    f = [date(y, 7, 4), date(y, 12, 25)] + ([date(y, 6, 19)] if y > 2021 else []) + ([date(y, 1, 1)] if date(y, 1, 1).weekday() != 5 else []); f = [d - one if d.weekday() == 5 else d + one if d.weekday() == 6 else d for d in f]
    return {*f, nth(y, 1, 0, 3), nth(y, 2, 0, 3), easter(y) - 2 * one, nth(y, 5, 0, -1), nth(y, 9, 0, 1), nth(y, 11, 3, 4)} | ({date(2025, 1, 9)} if y == 2025 else set())
DAYS = [d for y in range(2019, 2027) for d in (date(y, 1, 1) + i * one for i in range(366)) if d.year == y and d.weekday() < 5 and d not in closed(y)]
def trades(s, gap=3):
    T = []
    for d, n in sorted((d, n) for n, x in s.items() for d in shocks(x, gap)):
        i = next((k for k, x in enumerate(DAYS) if x > d), len(DAYS))
        if T and i - T[-1][0] < 5: T[-1][2].append(n)
        else: T.append([i, d, [n]])
    return [t for t in T if t[0] + 5 <= len(DAYS)]
J = {}
for l in open(R / "shocks/result.txt"):
    m = re.match(r"(\d{4}-\d\d-\d\d) (.+?)\s+traffic\s+(\d+)%.*trade\s+([+-]?\d+\.\d)%", l)
    if m: J[date.fromisoformat(m[1])] = (sorted(m[2].split(" + ")), float(m[4]) / 100)
u = list(csv.reader(open(R / "ships/money/uso.csv")))[1:]; ud = [date.fromisoformat(r[0]) for r in u]; uo, uc = (np.array([float(r[k]) for r in u]) for k in (1, 2)); k = [d for d in ud if d.year > 2018]
print(f"trading days 2019 to 2024, my calendar against the USO file: {len(set(k) ^ {d for d in DAYS if d <= k[-1]})} different")
for f in sys.argv[1:]:
    s = traffic(f); end = min(max(x) for x in s.values()); T = {t[1]: sorted(t[2]) for t in trades(s)}; old = {d: v for d, v in J.items() if d <= end}
    print(f"copy until {end}: {len(T)} trades, Jeffrey's until then {len(old)}, same day and same passages {sum(T.get(d) == v[0] for d, v in old.items())}"); [print("   different:", d, "mine", T.get(d), "| Jeffrey's", J.get(d, [None])[0]) for d in sorted(T.keys() | old.keys()) if T.get(d) != J.get(d, [None])[0]]
    print("   usual traffic ends 1, 3, 8 days before the two days:", [sum(len(shocks(x, g)) for x in s.values()) for g in (1, 3, 8)], "shocks")
x = np.array([v[1] for v in J.values()]); print(f"from the printed list: {len(x)} trades, average {x.mean():+.2%}, without the best {np.delete(x, x.argmax()).mean():+.2%}, right {np.mean(x > 0):.0%}, $50 -> {50 * np.prod(1 + x):.2f}, one trade swings {x.std(ddof=1):.1%}, so the average is known to +-{1.96 * x.std(ddof=1) / len(x) ** .5:.1%}")
ret = uc[4:] / uo[:-4] - 1 - .002; b = [(next(i for i, q in enumerate(ud) if q > d), v[1]) for d, v in J.items() if d < date(2024, 12, 20)]; idx, his = np.array([i for i, _ in b]), np.array([y for _, y in b]); z = ret[idx]
print(f"\nUSO, the {len(z)} trades until 2024 with my code: average {z.mean():+.2%} (Jeffrey's BNO for the same {his.mean():+.2%}), the two move together {np.corrcoef(z, his)[0, 1]:.2f}, same sign {np.mean((z > 0) == (his > 0)):.0%}")
yr = np.array([d.year for d in ud[:len(ret)]]); ok = np.array([d >= date(2019, 3, 1) for d in ud[:len(ret)]]); rng = np.random.default_rng(7); n = len(z)
def say(t, r): print(f"  {t:52} random {r.mean() / n:+.2%}, the shocks beat {np.mean(z.sum() > r):.1%}")
r = np.zeros(20000)
for i in idx: r += rng.choice(ret[ok & (yr == yr[i])], 20000)
say("any day of the same year (Jeffrey's way)", r)
def apart():
    tot = 0
    for y in sorted(set(yr[idx])):
        m, P = np.sum(yr[idx] == y), np.flatnonzero(ok & (yr == y))
        while True:
            p = np.sort(rng.choice(P, m, replace=False))
            if m == 1 or np.diff(p).min() >= 5: break
        tot += ret[p].sum()
    return tot
say("the same, but trades never overlap", np.array([apart() for _ in range(5000)]))
F = int(np.argmax(ok)); M = len(ret) - F; say("the real dates all moved along together", np.array([ret[F + (idx - F + q) % M].sum() for q in range(20, M - 20)]))
r = np.zeros(20000)
for i in idx: near = [q for q in range(max(F, i - 30), min(len(ret), i + 31)) if abs(q - i) >= 5]; r += ret[rng.choice(near, 20000)]
say("days within 6 weeks of the same shock", r)
