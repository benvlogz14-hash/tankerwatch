"""One fair ruler for daily and weekly trades with pretend money. A rule file has NAME, WHY, HOLD (1 to 5 trading days) and signal(P) -> table of numbers, days x tickers: -1 = bet on falling, +1 = bet on rising, 0 = nothing.
P[ticker] = open, high, low, close, volume until today; a -1 after today's close means: sell short at tomorrow's open, buy back at the close HOLD trading days later (HOLD=1: same day's close). +1 the other way round.
Costs: 0.10 % each way (0.15 % for doubled and fear funds) and a yearly lending fee. No new trade in a ticker while one is open.
The pot: $1,000, each trade a tenth of the pot (at most ten at a time).   python results/shorts/score.py <price folder> <rule.py> [first day]
For the sealed years the folder must hold the old prices too and the first day is 2022-01-01, or a rule that needs 200 days of past stays silent for most of 2022."""
import sys, glob, json, importlib.util, numpy as np, pandas as pd
from pathlib import Path
FEE = dict(VIXY=.06, UVXY=.10, BOIL=.12, KOLD=.10, UNG=.04, UCO=.05, SCO=.08, SOXL=.03, SOXS=.08, NUGT=.04, DUST=.08, TNA=.03, TZA=.06, FAS=.03, FAZ=.06, ERX=.04); WILD = set(FEE) - {"UNG"} | {"SVXY"}
NOT = {"_VIX", "_VIX3M", "_OVX", "CL_F", "BZ_F", "NG_F"}                          # to look at, not to sell
def prices(folder): return {Path(f).stem: pd.read_csv(f, index_col=0, parse_dates=True) for f in sorted(glob.glob(str(folder) + "/*.csv"))}
def rule(f): s = importlib.util.spec_from_file_location("r", f); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
def trades(P, sig, hold, start=None):
    out = []
    for t in sig.columns:
        if t in NOT or t not in P: continue
        p = P[t]; y = np.sign(sig[t].reindex(p.index).astype(float).fillna(0).to_numpy()); o, c = p.open.to_numpy(float), p.close.to_numpy(float); i = 0
        while i < len(p) - hold:
            if y[i] and o[i + 1] > 0 and (start is None or p.index[i] >= pd.Timestamp(start)):
                r = y[i] * (c[i + hold] / o[i + 1] - 1) - 2 * (.0015 if t in WILD else .001) - (FEE.get(t, .01) * hold / 252 if y[i] < 0 else 0); out.append((t + ("-" if y[i] < 0 else "+"), p.index[i + 1], p.index[i + hold], r)); i += hold
            else: i += 1
    return pd.DataFrame(out, columns=["ticker", "sold", "back", "gain"]).sort_values(["back", "sold"], ignore_index=True)
def pot(x, P):
    """day by day at closing prices, so a loss on the way counts too. Each trade gets a tenth of the pot, less if there is no more money free: never more than the pot is in trades."""
    if not len(x): return 1000., 0., 0.
    D = sorted(set().union(*[P[t[:-1]].index for t in x.ticker.unique()])); born = dict(tuple(x.groupby("sold"))); cash, live, line, used = 1000., [], [], 0.      # live = [stake, price path in % of the start, day in the trade, end result]
    val = lambda q: q[0] * (1 + q[1][min(q[2], len(q[1]) - 1)])
    for d in D:
        if d < x.sold.min() or d > x.back.max(): continue
        new = born.get(d); worth = cash + sum(map(val, live))
        if new is not None:
            each = min(.1 * worth, max(0., cash) / len(new))
            for t, s, b, g in new[["ticker", "sold", "back", "gain"]].itertuples(index=False):
                c = P[t[:-1]].close[s:b].to_numpy(float); y = -1 if t[-1] == "-" else 1; path = np.maximum(-1, y * (c / P[t[:-1]].open[s] - 1)); path[-1] = max(-1, g); live.append([each, path, -1, b]); cash -= each
        for q in live: q[2] += 1
        worth = cash + sum(map(val, live)); line.append(worth); used = max(used, sum(q[0] for q in live) / max(worth, 1e-9))
        for q in [q for q in live if q[3] <= d]: cash += val(q); live.remove(q)
    line = np.array(line); return float(line[-1]), float(1 - (line / np.maximum(1000, np.maximum.accumulate(line))).min()), used
def gains(P, t, hold):
    """what a trade signed on day i would bring, for every day i at once"""
    p, y = P[t[:-1]], -1 if t[-1] == "-" else 1; k = t[:-1]; o, c = p.open.shift(-1), p.close.shift(-hold)
    return (y * (c / o.where(o > 0) - 1) - 2 * (.0015 if k in WILD else .001) - (FEE.get(k, .01) * hold / 252 if y < 0 else 0))
def moved(P, x, hold, n, rng, start):
    """the same trades, all slid together by a random number of days: funds that move together stay together"""
    T = list(x.ticker.unique()); G = pd.concat({t: gains(P, t, hold) for t in T}, axis=1).sort_index(); G = G[pd.Timestamp(start):] if start else G; pos = G.index.get_indexer(x.sold) - 1; ok = pos >= 0; col = np.array([T.index(t) for t in x.ticker])[ok]; pos = pos[ok]; A = G.to_numpy()
    out = np.array([np.nanmean(A[(pos + k) % len(A), col]) for k in rng.integers(hold + 1, len(A) - hold, n)]); return out[~np.isnan(out)]
def grade(P, m, n=400, start=None, seed=1):
    sig = m.signal(P); x = trades(P, sig, m.HOLD, start)
    if len(x) < 20: return dict(name=m.NAME, trades=len(x), note="fewer than 20 trades")
    rng = np.random.default_rng(seed); wk = x.groupby(x.back.dt.to_period("Q")).gain.agg(["sum", "size"]).to_numpy(); b = rng.integers(0, len(wk), (4000, len(wk))); mean = wk[b, 0].sum(1) / wk[b, 1].sum(1)
    allday = pd.concat([trades(P, pd.DataFrame({t[:-1]: -1. if t[-1] == "-" else 1.}, index=P[t[:-1]].index), m.HOLD, start) for t in x.ticker.unique()])
    cnt = x.ticker.value_counts(); luck = moved(P, x, m.HOLD, n, rng, start); money, fall, used = pot(x, P); way = max(float((P[k[:-1]].high[s:b].max() / P[k[:-1]].open[s] - 1) if k[-1] == "-" else (1 - P[k[:-1]].low[s:b].min() / P[k[:-1]].open[s])) for k, s, b in x[["ticker", "sold", "back"]].itertuples(index=False)); yr = x.groupby(x.back.dt.year).gain.agg(["mean", "size"])
    ever = min(float(gains(P, k, m.HOLD).min()) for k in cnt.index)         # the worst such trade there ever was, all years
    return dict(name=m.NAME, hold=m.HOLD, trades=len(x), per_week=round(len(x) / max(1, (x.back.max() - x.sold.min()).days / 7), 2), right=round(float((x.gain > 0).mean()), 3), mean_pct=round(100 * x.gain.mean(), 3), worst_pct=round(100 * x.gain.min(), 1), worst_ever_pct=round(100 * ever, 1), mean_with_it_pct=round(100 * (x.gain.sum() + ever) / (len(x) + 1), 3),
                money=round(money), worst_fall=round(fall, 3), worst_on_the_way_pct=round(-100 * way, 1), pot_used=round(used, 2), sure_it_earns=round(float((mean > 0).mean()), 3), beats_random_days=round(float((x.gain.mean() > luck).mean()), 3), good_years=f"{int((yr['mean'] > 0).sum())} of {len(yr)}",
                every_day_right=round(float((allday.gain > 0).mean()), 3), every_day_mean_pct=round(100 * allday.gain.mean(), 3), tickers=cnt.head(6).to_dict())
def peeks(P, m, k=30):
    """does the rule look ahead? cut the prices at k days on which it trades and at k other days: every yes up to that day has to stay the same"""
    s = m.signal(P); D = np.array(sorted(set().union(*[p.index for p in P.values()]))); D = D[int(len(D) * .3):]; rng = np.random.default_rng(2); on = s.index[(s.astype(float).fillna(0) != 0).any(axis=1)]; on = on[on >= D[0]]; bad = 0
    for d in [*rng.choice(on, min(k, len(on)), replace=False), *rng.choice(D, k, replace=False)]:
        a = m.signal({t: p[:d] for t, p in P.items() if len(p[:d]) > 0}); z = [t for t in a.columns if t in s.columns]; u = a[z].astype(float).fillna(0); bad += int((u != s[z].reindex(u.index).astype(float).fillna(0)).to_numpy().sum())
    return bad
if __name__ == "__main__":
    P, m = prices(sys.argv[1]), rule(sys.argv[2]); start = sys.argv[3] if len(sys.argv) > 3 else None; g = grade(P, m, start=start); g["looks_ahead"] = peeks(P, m); print(json.dumps(g, default=str))
