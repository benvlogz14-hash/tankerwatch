"""How likely is it that a rule that works fails the tests, and that a useless one passes? 2022 numbers only, neither 2021 nor 2023 is read.
Pretend years are dealt from the 47 weeks of 2022 in runs of 4 weeks; 'skill kept' = the share of weeks where the ships' swing stays with its own week (the rest are dealt out).
python results/ships/donald/power.py"""
import sys
import numpy as np, pandas as pd
from pathlib import Path
HERE = Path(__file__).parent; sys.path.insert(0, str(HERE.parent)); import berths, check
def weeks():
    ref = check.moored(berths.load()); w = check.weekly(ref, ref).net; V = slice("2022-02-04", "2022-12-23")
    y = pd.read_csv(HERE / "eia.csv", parse_dates=["week"]).set_index("week").net[:V.stop]; a13 = y.shift(1).rolling(13).mean()
    riv = pd.DataFrame(dict(a13=a13, last_week=y.shift(1), last_year=y.shift(52), avg4=y.shift(1).rolling(4).mean())).sub(y, axis=0).abs()
    return pd.concat([(.5 * (w - w.shift(1).rolling(13, min_periods=4).mean())).rename("ship"), (y - a13).rename("off"), riv], axis=1)[V].dropna().to_numpy()
def dealt(A, n, keep, rng):
    B = A[np.concatenate([(np.arange(4) + x) % len(A) for x in rng.integers(0, len(A), n // 4 + 1)])[:n]].copy(); B[:, 0] = np.where(rng.random(n) < keep, B[:, 0], rng.permutation(B[:, 0])); return B
def test(B, mark, rng):
    """beats all four simple guesses, and this share of dealt copies"""
    me = np.abs(B[:, 0] - B[:, 1]).mean(); P = np.array([rng.permutation(len(B)) for _ in range(500)]); return me < B[:, 2:].mean(0).min() and (np.abs(B[:, 0][P] - B[:, 1]).mean(1) > me).mean() >= mark
if __name__ == "__main__":
    A, rng = weeks(), np.random.default_rng(5); print("skill kept | A: 2021 at 95 %, then 2023 at 99 %       | B: 2021 only has to beat the 13-week average, then both years together at 99 %")
    for keep in (1, .7, .5, 0):
        r = []
        for _ in range(3000):
            a, b = dealt(A, 43, keep, rng), dealt(A, 50, keep, rng); one = test(a, .95, rng); gate = np.abs(a[:, 0] - a[:, 1]).mean() < a[:, 2].mean()
            r.append((one, one and test(b, .99, rng), gate, gate and test(np.vstack([a, b]), .99, rng)))
        p = np.mean(r, 0); print(f"{keep:10.0%} | 2021 passed {p[0]:4.0%}, both passed {p[1]:6.1%}        | 2021 good enough to go on {p[2]:4.0%}, passed in the end {p[3]:6.1%}")
