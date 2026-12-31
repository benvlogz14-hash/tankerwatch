"""Donald's five bets on a fall (results/arena/falls/DONALD.md), run by Jeffrey as written, on days until the end of 2021. F3 (fund bets, CFTC) is not in here.
python results/shorts/donald/falls.py <folder>     continuous front futures from Yahoo; closes only. In the first ten business days of a month these series hold one contract for most markets, but not for all."""
import sys, time, requests, numpy as np, pandas as pd; from pathlib import Path
M = "CL BZ NG RB HO GC SI HG PL ZC ZS ZW KC SB CC CT LE".split(); F = Path(sys.argv[1])
def get(t):
    f = F / f"{t.replace('=', '_').replace('^', '_')}.csv"
    if not f.exists():
        r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{t}", params=dict(period1=1072915200, period2=1640995200, interval="1d"), headers={"User-Agent": "Mozilla/5.0"}, timeout=40).json()["chart"]["result"][0]; time.sleep(.3)
        pd.Series(r["indicators"]["quote"][0]["close"], index=pd.to_datetime(r["timestamp"], unit="s").normalize(), name="close").dropna().to_csv(f)
    s = pd.read_csv(f, index_col=0, parse_dates=True).close; s = s[(s > 0) & ~s.index.duplicated()]; return s[:"2021-12-31"]
G = {}
for m in M:
    try: G[m] = get(m + "=F")
    except KeyError: print(m, "has no prices there, left out")
C = pd.DataFrame(G).sort_index(); spy = get("SPY").reindex(C.index).ffill(); C = C[C.notna().sum(axis=1) >= 8]; spy = spy.reindex(C.index)
n = pd.Series(1, C.index).groupby(C.index.to_period("M")).cumsum(); left = pd.Series(1, C.index).groupby(C.index.to_period("M")).transform("size") - n; I = np.arange(len(C))
def bets(sig, out):                                                               # sig: yes at close i (entry there), out: row number of the exit
    r = []
    for m in C:
        c = C[m].ffill(limit=3).to_numpy(); i = 0; y = sig[m].to_numpy(bool)
        while i < len(c):
            j = out[i]
            if y[i] and i < j < len(c) and np.isfinite(c[i]) and np.isfinite(c[j]): r.append((m, i, j, 1 - c[j] / c[i] - .0015 - .03 * (C.index[j] - C.index[i]).days / 365)); i = j
            else: i += 1
    return pd.DataFrame(r, columns=["m", "i", "j", "gain"])
A = lambda v: pd.DataFrame(np.repeat(np.asarray(v)[:, None], C.shape[1], 1), C.index, C.columns); ahead = np.minimum(I + 5, len(C))
def at(k): return np.array([next((j for j in range(i, min(i + 12, len(C))) if n.iloc[j] == k), len(C)) for i in I])
R = np.log(C).diff(); w = R.rolling(20).std(); f2 = (w > 1.5 * w.shift(10)) & (C < C.shift(5)); per = C.index.to_period("M"); base = C.groupby(per).last().shift(1).reindex(per).set_axis(C.index); sb = spy.groupby(per).last().shift(1).reindex(per).set_axis(C.index)
f5 = (C / base - 1).sub(spy / sb - 1, axis=0).gt(.10) & A(left == 5); yr = C.groupby(C.index.year).last().pct_change().shift(1); top = yr.rank(axis=1, ascending=False) <= 3; f4 = top.reindex(C.index.year).set_axis(C.index) & A((n == 5) & (C.index.month == 1))
last = np.array([i + left.iloc[i] for i in I]); T = {"F1 roll": (A(n == 4), at(9)), "F2 risk cutters": (f2.shift(1, fill_value=False), ahead), "F4 January": (f4, at(10)), "F5 month end": (f5.shift(1, fill_value=False), last)}
rng = np.random.default_rng(3)
for k, (s, o) in T.items():
    b = bets(s, o); b["y"] = C.index[b.i].year; g = b.groupby("i").gain.agg(["sum", "size"]); lucky = []; L = C.ffill(limit=3).to_numpy(); col = {m: a for a, m in enumerate(C)}; blocks = [(y, [(col[m], j - i) for m, i, j in zip(q.m, q.i, q.j)]) for (i, y), q in b.groupby(["i", "y"])]; days = {y: I[C.index.year == y] for y in b.y.unique()}
    for _ in range(1500):
        t = 0.; q = 0
        for y, z in blocks:
            i = rng.choice(days[y])
            for a, d in z:
                if i + d < len(L) and np.isfinite(L[i, a]) and np.isfinite(L[i + d, a]): t += 1 - L[i + d, a] / L[i, a] - .0015 - .03 * d * 1.45 / 365; q += 1
        lucky.append(t / max(q, 1))
    by = b.groupby("m").gain.sum(); ys = b.groupby("y").gain.sum(); luck = np.mean(b.gain.mean() > np.array(lucky)); ok = b.gain.mean() > 0 and luck >= .99 and (by > 0).mean() > .5 and ys.sum() - ys.max() > 0
    print(f"{k:16} {len(b):4} bets | right {(b.gain > 0).mean():.1%} | average {b.gain.mean():+.2%} | win {b.gain[b.gain > 0].mean():+.1%} loss {b.gain[b.gain <= 0].mean():+.1%} worst {b.gain.min():+.1%} | markets that earn {(by > 0).sum()} of {len(by)} | without the best year {ys.sum() - ys.max():+.2f} | beats random days {luck:.1%} | {'PASSED' if ok else 'not passed'}")
