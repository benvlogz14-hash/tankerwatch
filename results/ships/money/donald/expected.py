"""M3: what is it worth to know the official number, measured against a better guess of what traders expected? Fixed in TRIED.md before it was run.
python results/ships/money/donald/expected.py      stocks_1982.csv: EIA, WCESTUS1, weekly crude stocks without the reserve, up to December 2024"""
import numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).parent; COST, FIRST = .001, "2017-04-01"; rng = np.random.default_rng(11)
e = pd.read_csv(H.parent.parent / "donald/eia.csv", parse_dates=["week", "published"]).set_index("week"); p = pd.read_csv(H.parent / "uso.csv", index_col=0, parse_dates=True)
old = pd.read_csv(H / "stocks_1982.csv", parse_dates=["week"]).set_index("week").stocks.diff() / 1000
def season(y, years):
    """average of the same week in the years before: 52, 104, ... weeks back"""
    return pd.concat([y.shift(52 * k) for k in range(1, years + 1)], axis=1).mean(axis=1)
def day(week): return e.published.get(week, week + pd.Timedelta("5D"))
C, O = p.close, p.open
def before(d): return C.index.searchsorted(d) - 1
move = pd.Series({w: C.iloc[before(day(w))] / C.iloc[C.index.searchsorted(w, "right") - 1] - 1 for w in old.index if w >= p.index[0] and w <= e.index[-1]})
def learned(y, X):
    X = X.assign(one=1.0).dropna(); X = X[X.index.isin(y.dropna().index)]; out = {}
    for w in X.index[X.index >= pd.Timestamp(FIRST)]:
        a = X.index < w - pd.Timedelta("1D"); b = np.linalg.lstsq(X[a].to_numpy(), y.loc[X.index[a]].to_numpy(), rcond=None)[0]; out[w] = X.loc[w].to_numpy() @ b
    return pd.Series(out)
Y = {"stocks": (old[:"2024-12-20"], season(old, 5), -1), "net": (e.net, season(e.net, 1), -1)}
if __name__ == "__main__":
    for name, (y, s, sign) in Y.items():
        a13 = y.shift(1).rolling(13).mean(); X = pd.DataFrame(dict(season=s, last=y.shift(1), a13=a13, move=move)); L = learned(y, X)
        for lab, g in (("13-week average (M1)", a13), ("A season", s), ("B learned", L)):
            q = pd.DataFrame(dict(z=sign * (y - g), miss=(y - g).abs())).reindex(L.index).dropna(); d = [day(w) for w in q.index]; i = C.index.searchsorted(d); ok = np.array([k + 4 < len(C) and C.index[k] == x for k, x in zip(i, d)])
            q, i = q[ok], i[ok]; yr = np.array([x.year for x in C.index[i]]); sg = np.where(q.z > 0, 1, -1); print(f"\n{name}, against {lab}: {len(q)} weeks from {q.index[0].date()}, this guess misses the number by {q.miss.mean():.2f}")
            for ex, r in {"next open": O.to_numpy()[i] / C.to_numpy()[i - 1] - 1, "report day close": C.to_numpy()[i] / C.to_numpy()[i - 1] - 1, "1 day later": C.to_numpy()[i + 1] / C.to_numpy()[i - 1] - 1, "4 days later": C.to_numpy()[i + 4] / C.to_numpy()[i - 1] - 1}.items():
                me = (sg * r).mean(); luck = np.mean([(rng.permutation(sg) * r).mean() < me for _ in range(5000)]); n = yr != 2020
                print(f"  {ex:17} both ways {1e4*(me-COST):+4.0f}, without 2020 {1e4*((sg*r)[n].mean()-COST):+4.0f} | only buying {1e4*(r[sg>0].mean()-COST):+4.0f} (every week {1e4*(r.mean()-COST):+4.0f}) | moves with the price {np.corrcoef(q.z, r)[0,1]:+.2f}, without 2020 {np.corrcoef(q.z[n], r[n])[0,1]:+.2f} | beats {luck:.1%}")
