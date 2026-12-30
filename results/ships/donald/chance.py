"""Is it worth opening 2023? 2021 as it came, 2023 dealt out of years we know, the verdict of LOCK.md. 2023 is not read.   python results/ships/donald/chance.py"""
import sys
import numpy as np, pandas as pd
from pathlib import Path
HERE = Path(__file__).parent; sys.path[:0] = [str(HERE), str(HERE.parent)]; import berths, check
E = pd.read_csv(HERE / "eia.csv", parse_dates=["week"]).set_index("week"); ref = check.moored(berths.load()); rng = np.random.default_rng(5)
Y = {y: check.year(E, str(berths.H / f"tracks_{y}.csv.xz"), a, b, ref) for y, a, b in ((2021, "2021-02-05", "2021-11-26"), (2022, "2022-02-04", "2022-12-23"))}
def deal(A, n, keep):
    B = A[np.concatenate([(np.arange(4) + x) % len(A) for x in rng.integers(0, len(A), n // 4 + 1)])[:n]].copy(); B[:, 0] = np.where(rng.random(n) < keep, B[:, 0], rng.permutation(B[:, 0])); return B
def ok(B, mark):
    me = np.abs(B[:, 0] - B[:, 1]).mean(); P = np.array([rng.permutation(len(B)) for _ in range(500)]); return me < B[:, 2:].mean(0).min() and (np.abs(B[:, 0][P] - B[:, 1]).mean(1) > me).mean() >= mark
alone = lambda B: np.abs(B[:, 0] - B[:, 1]).mean() < B[:, 2].mean()
if __name__ == "__main__":
    for k in ("net", "exports", "sea"):
        A = {y: q[k][["ship", "off", "avg13", "last_week", "last_year", "avg4"]].dropna().to_numpy() for y, q in Y.items()}; both = np.vstack(list(A.values())); first = A[2021]
        print(f"\n{k}: 2021 and 2022 together, {len(both)} weeks: ships miss {np.abs(both[:, 0] - both[:, 1]).mean():.0f}, 13-week average {both[:, 2].mean():.0f}, goes together {np.corrcoef(both[:, 0], both[:, 1])[0, 1]:+.2f}" + ("   <- the lock" if k == "net" else "   (as if it had been the deciding one; hindsight)"))
        for text, src in (("2022", A[2022]), ("2021 and 2022 mixed", both), ("2021", first)):
            r = [(alone(b), alone(b) and ok(np.vstack([first, b]), .99), alone(b) and ok(b, .99)) for b in (deal(src, 48, 1) for _ in range(2000))]
            print(f"  2023 like {text:20} better than the 13-week average {np.mean([x[0] for x in r]):4.0%} | PASSED by the lock {np.mean([x[1] for x in r]):5.1%} | 2023 by itself at 99 % {np.mean([x[2] for x in r]):5.1%}")
        r = [alone(b) and ok(np.vstack([first, b]), .99) for b in (deal(both, 48, 0) for _ in range(2000))]; print(f"  2023 without any skill: PASSED {np.mean(r):.1%}")
