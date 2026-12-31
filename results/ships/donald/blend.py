"""The blend: official numbers of the past + ships. Fitted once on 2021 to 2025 and frozen for LOCK3.md.   python results/ships/donald/blend.py
off = a + b * (last week - average of 13) + c * (average of 4 - average of 13) + d * (ships' swing of J3). 'plain' = the same without the ships, that is the rival to beat.
Then: how often would a new year say PASSED? Dealt out of the weeks 2023 to 2025, each guessed by a blend that only knew the weeks before it."""
import sys, json, numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).parent; sys.path[:0] = [str(H.parent)]; import check; from berths import load
def table(e, f, first, last, ref):
    q = check.year(e, f, first, last, ref)["net_sea"]; o = e.sea - e.exports; a = o.shift(1).rolling(13).mean()
    return q.assign(one=1., last=(o.shift(1) - a).reindex(q.index), four=(o.shift(1).rolling(4).mean() - a).reindex(q.index))
PLAIN, SHIPS = ["one", "last", "four"], ["one", "last", "four", "ship"]
fit = lambda q, X: np.linalg.lstsq(q[X].to_numpy(), q.off.to_numpy(), rcond=None)[0]
def grade(q, deals=2000, rng=None):
    """q with columns off, blend, plain and the four simple guesses' misses -> misses and the share of dealt copies beaten (the ships' part is dealt to other weeks)"""
    rng = rng or np.random.default_rng(1); off, b, p = q.off.to_numpy(), q.blend.to_numpy(), q.plain.to_numpy(); m = np.abs(b - off).mean(); part = b - p
    luck = np.array([np.abs(p + rng.permutation(part) - off).mean() for _ in range(deals)]); return m, np.abs(p - off).mean(), q[["avg13", "last_week", "last_year", "avg4"]].mean().min(), (luck > m).mean()
if __name__ == "__main__":
    e = pd.read_csv(H / "eia.csv", parse_dates=["week"]).set_index("week"); ref = check.moored(load()); T = str(H.parent / "tracks_")
    A = pd.concat([table(e, f"{T}{y}.csv.xz", a, b, ref) for y, a, b in ((2021, "2021-02-05", "2021-11-26"), (2022, "2022-02-04", "2022-12-23"))])
    N = table(e, "+".join(f"{T}{y}.csv.xz" for y in (2023, 2024, 2025)), "2023-02-03", "2025-12-26", ref); Q = pd.concat([A, N])
    w = {k: dict(zip(X, np.round(fit(Q, X), 4))) for k, X in (("blend", SHIPS), ("plain", PLAIN))}; print("frozen on", len(Q), "weeks:", w); (H / "blend.json").write_text(json.dumps({k: {a: float(b) for a, b in v.items()} for k, v in w.items()}, indent=1))
    for k, X in (("blend", SHIPS), ("plain", PLAIN)): N[k] = [N[X].iloc[i].to_numpy() @ fit(pd.concat([A, N.iloc[:i]]), X) for i in range(len(N))]
    for y, q in [*N.groupby(N.index.year), ("all", N)]: m, p, s, d = grade(q); print(f"{y}: blend {m:.0f}, plain {p:.0f}, J3 {np.abs(q.ship - q.off).mean():.0f}, best simple guess {s:.0f} | beats {d:.1%} of dealt copies | right side of the average: blend {np.mean(np.sign(q.blend) == np.sign(q.off)):.0%}, plain {np.mean(np.sign(q.plain) == np.sign(q.off)):.0%}")
    rng = np.random.default_rng(5); print("\nhow often a new year says PASSED (beats plain, beats the best simple guess, 95 % / 99 % of dealt copies)\nweeks | skill kept | 95 % | 99 %")
    for n in (26, 39, 50):
        for keep in (1, .5, 0):
            r = []
            for _ in range(1500):
                q = N.iloc[(rng.integers(0, len(N), n // 4 + 1)[:, None] + np.arange(4)).ravel()[:n] % len(N)].copy(); part = (q.blend - q.plain).to_numpy(); q["blend"] = q.plain + np.where(rng.random(n) < keep, part, rng.permutation(part))
                m, p, s, d = grade(q, 400, rng); ok = m < p and m < s; r.append((ok and d >= .95, ok and d >= .99))
            r = np.mean(r, 0); print(f"{n:5} | {keep:10.0%} | {r[0]:4.0%} | {r[1]:4.0%}")
