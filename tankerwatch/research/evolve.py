"""Breeds trading rules, year after year, and trades each new year blind.

Before every year: 4 generations of 250 rules, scored on earlier years only; winners survive, mix and mutate, and carry over to the
next year. The 20 best share the money for the year. A rule: 1 to 5 yes/no signals, how many must agree, and how much stays in oil otherwise.
Score = steadiness on the past, half crude oil and half the other fuels. Long only, no borrowing, 0.15 % per dollar traded, one day late.
Design fixed before the first run. ``luck`` runs the same breeding with the signals slid to the wrong days.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .learner import daily

POP, GENS, TOP = 250, 4, 20


def signals(d: pd.DataFrame) -> tuple[np.ndarray, list[str]]:
    p, g = d["price"], d["gap"]; s: dict[str, pd.Series] = {}; r = p.pct_change(); vol = r.rolling(40).std()
    for n in (10, 20, 40, 60, 90, 120, 180, 250):
        s[f"up over {n}"] = p > p.shift(n); s[f"above {n} average"] = p > p.rolling(n).mean(); s[f"no {n} low lately"] = (p <= p.rolling(n).min()).rolling(20).max() == 0
    for k in (5, 10, 20):
        m = g.rolling(k).mean(); s[f"switch pays ({k})"] = m < 0
        for n in (40, 60, 90, 120):
            s[f"switch easing ({k},{n})"] = m < m.shift(n)
    for n in (120, 250, 500):
        s[f"calmer than {n}"] = vol < vol.rolling(n).median()
    for c in d.columns:
        if ":" in c and not c.startswith("cushing"):
            for k in (1, 20, 40):
                s[f"{c} high ({k})"] = d[c].rolling(k, min_periods=1).mean() > 0
    a = np.column_stack([x.fillna(False).to_numpy(bool) for x in s.values()]); return np.concatenate([a, ~a], 1), list(s) + ["not " + k for k in s]


def breed(fuels: dict[str, pd.DataFrame], seed: int, luck: bool = False, first: int = 1995):
    """fuels: name -> price, gap and weekly columns by date; the first one is crude oil."""
    rng = np.random.default_rng(seed); X, R, Y = {}, {}, {}; names: list[str] = []; last = max(d.index[-1].year for d in fuels.values()); y0 = min(d.index[0].year for d in fuels.values())
    for f, d in fuels.items():
        x, names = signals(d); p = d["price"].to_numpy(float); R[f] = np.append(0, p[1:] / p[:-1] - 1); Y[f] = d.index.year.to_numpy()
        X[f] = (np.roll(x, rng.integers(500, len(x) - 500), 0) if luck else x).astype(np.float32)
    n = len(names); main = next(iter(fuels)); cache: dict = {}

    def new():
        k = int(rng.integers(1, 6)); return (tuple(sorted(rng.choice(n, k, False).tolist())), int(rng.integers(1, k + 1)), float(rng.choice([0, .25, .5])))

    def child(a, b):
        pool = sorted(set(a[0]) | set(b[0])); k = int(np.clip(len(a[0]) + rng.integers(-1, 2), 1, min(5, len(pool)))); s = set(rng.choice(pool, k, False).tolist())
        if rng.random() < .5:
            s = set(list(s)[1:]) | {int(rng.integers(n))}
        return tuple(sorted(s)), int(np.clip(a[1] + rng.integers(-1, 2), 1, len(s))), a[2] if rng.random() < .8 else float(rng.choice([0, .25, .5]))

    def wish(f, rules):
        return np.column_stack([r[2] + (1 - r[2]) * (X[f][:, list(r[0])].sum(1) >= r[1]) for r in rules])

    def stats(rules):
        todo = [r for r in dict.fromkeys(rules) if r not in cache]
        if todo:
            out = np.zeros((len(todo), len(fuels), last - y0 + 2, 3))
            for i, f in enumerate(fuels):
                v = daily(wish(f, todo), R[f]); e = np.searchsorted(Y[f], np.arange(y0, last + 2))
                for j, c in enumerate((v, v * v)):
                    cs = np.vstack([np.zeros(len(todo)), np.cumsum(c, 0)]); out[:, i, :, j] = cs[e].T
                out[:, i, :, 2] = e
            cache.update(zip(todo, out))

    def score(rules, year):          # everything before 1 January of ``year``
        stats(rules); a = np.array([cache[r][:, year - y0] for r in rules]); m = a[..., 0] / np.maximum(a[..., 2], 1); sd = np.sqrt(np.maximum(a[..., 1] / np.maximum(a[..., 2], 1) - m * m, 1e-12)); q = m / sd * 252 ** .5
        ok = a[0, :, 2] > 750; o = [i for i in range(1, len(fuels)) if ok[i]]
        return q[:, 0] if not o else .5 * q[:, 0] + .5 * q[:, o].mean(1)
    pop = [new() for _ in range(POP)]; W = {f: np.zeros(len(R[f])) for f in fuels}; diary = []
    for year in range(first, last + 1):
        for _ in range(GENS):
            q = score(pop, year); pop = [pop[i] for i in np.argsort(-q)]; keep = list(dict.fromkeys(pop))[:POP // 4]
            pop = keep + [child(keep[rng.integers(len(keep))], keep[rng.integers(len(keep))]) for _ in range(POP // 2)]; pop += [new() for _ in range(POP - len(pop))]
        q = score(pop, year); u = list(dict.fromkeys(pop[i] for i in np.argsort(-q)))[:TOP]
        for f in fuels:
            y = np.where(Y[f] == year)[0]
            if len(y):
                W[f][y[0]:y[-1] + 1] = wish(f, u)[y[0]:y[-1] + 1].mean(1)
        c = pd.Series([names[i] for r in u for i in r[0]]).value_counts(); diary.append({"year": year, "best_on_the_past": float(q.max()), "used_most": c.head(4).to_dict()})
    return {f: pd.Series(daily(W[f], R[f]), fuels[f].index)[lambda v: v.index.year >= first] for f in fuels}, len(cache), diary
