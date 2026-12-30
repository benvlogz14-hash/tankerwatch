"""If 2023 and 2024 together become a new exam: which number should decide, and how often would a good or a useless rule pass? Only 2021 and 2022, both open now, are read.
python results/ships/donald/newlock.py      'by sea' = imports by sea minus exports, so without the Canadian oil, most of which comes by pipe where no ship can see it"""
import numpy as np, pandas as pd
from chance import E, ref, deal, rng, berths, check
def rows(k, a, b, w):
    y = E[k][:b]; a13 = y.shift(1).rolling(13).mean(); riv = dict(avg13=a13, last_week=y.shift(1), last_year=y.shift(52), avg4=y.shift(1).rolling(4).mean())
    s = {"by sea": w.net, "net": w.net, "exports": w.exports, "sea": w.sea}[k]
    return pd.concat([(.5 * (s - s.shift(1).rolling(13, min_periods=4).mean())).rename("ship"), (y - a13).rename("off")] + [(v - y).abs().rename(n) for n, v in riv.items()], axis=1)[a:b].dropna()
def good(B, mark, n=1000):
    me = np.abs(B[:, 0] - B[:, 1]).mean(); P = np.array([rng.permutation(len(B)) for _ in range(n)]); return me < B[:, 2:].mean(0).min() and (np.abs(B[:, 0][P] - B[:, 1]).mean(1) > me).mean() >= mark
E["by sea"] = E.sea - E.exports; W = {y: check.weekly(check.moored(berths.load(berths.H / f"tracks_{y}.csv.xz")), ref) for y in (2021, 2022)}
e = E["2021-02-05":"2022-12-23"]; c = lambda s: s - s.shift(1).rolling(13).mean()
print(f"weekly swing: net {c(E.net)[e.index].abs().mean():.0f}, of that Canada {c(E.canada)[e.index].abs().mean():.0f}; by sea alone {c(E['by sea'])[e.index].abs().mean():.0f}")
for k in ("net", "by sea", "exports", "sea"):
    A = {y: rows(k, a, b, W[y]) for y, a, b in ((2021, "2021-02-05", "2021-11-26"), (2022, "2022-02-04", "2022-12-23"))}; both = pd.concat(A.values()).to_numpy()
    print(f"\n{k}: " + "; ".join(f"{y}: ships miss {(q.ship - q.off).abs().mean():.0f}, 13-week average {q.avg13.mean():.0f}, goes together {q.ship.corr(q.off):+.2f}" for y, q in A.items()))
    for keep in (1, .7, .5, 0):
        r = [(good(b[:], .99), good(b[:], .995)) for b in (deal(both, 97, keep) for _ in range(1500))]; print(f"   skill kept {keep:4.0%}: passes 2023 and 2024 together at 99 % {np.mean([x[0] for x in r]):4.0%}, at 99.5 % {np.mean([x[1] for x in r]):4.0%}")
