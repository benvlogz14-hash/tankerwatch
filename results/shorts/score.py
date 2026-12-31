"""One fair ruler for daily and weekly trades with pretend money. A rule file has NAME, WHY, HOLD (1 to 5 trading days) and signal(P) -> table of numbers, days x tickers: -1 = bet on falling, +1 = bet on rising, 0 = nothing.
P[ticker] = open, high, low, close, volume until today; a -1 after today's close means: sell short at tomorrow's open, buy back at the close HOLD trading days later (HOLD=1: same day's close). +1 the other way round.
Costs: 0.10 % each way (0.15 % for doubled and fear funds) and a yearly lending fee. No new trade in a ticker while one is open.
The pot: $1,000, each trade a tenth of the pot (at most ten at a time).   python results/shorts/score.py <price folder> <rule.py>"""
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
def pot(x):
    if not len(x): return 1000., 0.
    line = 1000 * np.cumprod(np.maximum(0, 1 + .1 * x.groupby("back").gain.apply(lambda g: g.sum() if len(g) <= 10 else g.mean() * 10))); return float(line.iloc[-1]), float(1 - (line / np.maximum(1000, line.cummax())).min())
def grade(P, m, n=400, start=None, seed=1):
    sig = m.signal(P); x = trades(P, sig, m.HOLD, start)
    if len(x) < 20: return dict(name=m.NAME, trades=len(x), note="fewer than 20 trades")
    rng = np.random.default_rng(seed); wk = x.groupby(x.back.dt.to_period("Q")).gain.agg(["sum", "size"]).to_numpy(); b = rng.integers(0, len(wk), (4000, len(wk))); mean = wk[b, 0].sum(1) / wk[b, 1].sum(1)
    allday = pd.concat([trades(P, pd.DataFrame({t[:-1]: -1. if t[-1] == "-" else 1.}, index=P[t[:-1]].index), m.HOLD, start) for t in x.ticker.unique()]); by = {t: g.gain.to_numpy() for t, g in allday.groupby("ticker")}; cnt = x.ticker.value_counts()
    luck = np.array([np.concatenate([rng.choice(by[t], k) for t, k in cnt.items()]).mean() for _ in range(n)]); money, fall = pot(x); yr = x.groupby(x.back.dt.year).gain.agg(["mean", "size"])
    return dict(name=m.NAME, hold=m.HOLD, trades=len(x), per_week=round(len(x) / max(1, (x.back.max() - x.sold.min()).days / 7), 2), right=round(float((x.gain > 0).mean()), 3), mean_pct=round(100 * x.gain.mean(), 3), worst_pct=round(100 * x.gain.min(), 1),
                money=round(money), worst_fall=round(fall, 3), sure_it_earns=round(float((mean > 0).mean()), 3), beats_random_days=round(float((x.gain.mean() > luck).mean()), 3), good_years=f"{int((yr['mean'] > 0).sum())} of {len(yr)}",
                every_day_right=round(float((allday.gain > 0).mean()), 3), every_day_mean_pct=round(100 * allday.gain.mean(), 3), tickers=cnt.head(6).to_dict())
def peeks(P, m, k=4):
    """does the rule look ahead? cut the prices at some day: every yes before that day has to stay the same"""
    s = m.signal(P); D = sorted(set().union(*[p.index for p in P.values()])); bad = 0
    for d in [D[int(len(D) * q)] for q in np.linspace(.55, .95, k)]:
        a = m.signal({t: p[:d] for t, p in P.items() if len(p[:d]) > 0}); z = [t for t in a.columns if t in s.columns]; u = a[z].astype(float).fillna(0); bad += int((u != s[z].reindex(u.index).astype(float).fillna(0)).to_numpy().sum())
    return bad
if __name__ == "__main__":
    P, m = prices(sys.argv[1]), rule(sys.argv[2]); g = grade(P, m); g["looks_ahead"] = peeks(P, m); print(json.dumps(g, default=str))
