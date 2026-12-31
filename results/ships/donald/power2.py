"""How often would the new exam (LOCK2.md) pass a good and a useless rule? 2023 (48 weeks), and what is there of 2024 and 2025, dealt out of 2021 and 2022 in runs of 4 weeks. 2023 and 2024 are not read.
'skill kept' = the share of weeks where the ships' swing stays with its own week, the rest is dealt out.   python results/ships/donald/power2.py"""
import sys
import numpy as np, pandas as pd
from pathlib import Path
HERE = Path(__file__).parent; sys.path.insert(0, str(HERE.parent)); import berths, check
e = pd.read_csv(HERE / "eia.csv", parse_dates=["week"]).set_index("week"); ref = check.moored(berths.load()); rng = np.random.default_rng(5)
A = pd.concat([check.year(e, str(berths.H / f"tracks_{y}.csv.xz"), a, b, ref)["net_sea"] for y, a, b in ((2021, "2021-02-05", "2021-11-26"), (2022, "2022-02-04", "2022-12-23"))]).dropna().to_numpy()
def deal(n, keep):
    B = A[np.concatenate([(np.arange(4) + x) % len(A) for x in rng.integers(0, len(A), n // 4 + 1)])[:n]].copy(); B[:, 0] = np.where(rng.random(n) < keep, B[:, 0], rng.permutation(B[:, 0])); return B
off = lambda B: np.abs(B[:, 0] - B[:, 1]).mean()
def one(keep, n):
    a, b = deal(48, keep), deal(n, keep); t = np.vstack([a, b]); P = np.array([rng.permutation(48 + n) for _ in range(1000)]); all_ = off(t) < t[:, 2:].mean(0).min() and (np.abs(t[:, 0][P] - t[:, 1]).mean(1) > off(t)).mean() >= .99
    x, y = off(a) < a[:, 2].mean(), off(b) < b[:, 2].mean(); return all_, all_ and x, all_ and x and y, y
for n, text in ((20, "2023 and the second half of 2024, 68 weeks"), (73, "2023, July 2024 to December 2025, 121 weeks"), (104, "February 2023 to December 2025 without a gap, 152 weeks")):
    print(f"\n{text}\nskill kept | PASSED | and 2023 alone better than the average | and the rest alone too")
    for keep in (1, .7, .5, 0):
        r = np.mean([one(keep, n) for _ in range(3000)], 0); print(f"{keep:10.0%} | {r[0]:6.1%} | {r[1]:37.1%} | {r[2]:.1%}")
