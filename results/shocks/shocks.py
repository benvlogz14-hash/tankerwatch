"""The test of README.md. python results/shocks/shocks.py"""
import json, sys, time, urllib.parse, urllib.request, numpy as np, pandas as pd
B = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0/query?"
P = {"Hormuz": 6, "Malacca": 5, "Suez": 1, "Bab el-Mandeb": 4, "Bosporus": 3, "Panama": 2}
COST, DEALS = .002, 5000
def get(u): return json.load(urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=40))
def ships(n):
    out, off = [], 0
    while True:
        f = get(B + urllib.parse.urlencode({"where": f"portid='chokepoint{n}'", "outFields": "date,n_tanker", "orderByFields": "date", "resultOffset": off, "resultRecordCount": 1000, "f": "json"}))["features"]
        out += [(x["attributes"]["date"], x["attributes"]["n_tanker"]) for x in f]; off += len(f)
        if not f: break
    s = pd.DataFrame(out, columns=["d", "n"]); s.index = pd.to_datetime(s.d); return s.n[~s.index.duplicated()].asfreq("D")
def prices(t):
    r = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{t}?period1=1514764800&period2={int(time.time())}&interval=1d")["chart"]["result"][0]; q = r["indicators"]["quote"][0]
    d = pd.DataFrame({"open": q["open"], "close": q["close"]}, index=pd.to_datetime(r["timestamp"], unit="s").normalize()).dropna(); return d[d.open > 0]
def shocks(s):
    two, base = s.rolling(2).mean(), s.rolling(56).mean().shift(4); out, last = [], None      # base ends three days before the first of the two days
    for d in s.index[(two <= .6 * base).to_numpy()]:
        if last is None or (d - last).days > 30: out.append((d, two[d] / base[d]))
        last = d if last is None or (d - last).days > 30 else last
    return out
def result(p, i, hold): return p.close.iloc[i + hold - 1] / p.open.iloc[i] - 1 - COST if i + hold <= len(p) else np.nan
if __name__ == "__main__":
    S = {k: ships(n) for k, n in P.items()}; px = {t: prices(t) for t in ("BNO", "USO")}; b = px["BNO"]
    print("ships", {k: (str(s.index[0].date()), str(s.index[-1].date()), int(s.isna().sum())) for k, s in S.items()}, "| BNO", b.index[0].date(), b.index[-1].date())
    E = sorted((d, k, r) for k, s in S.items() for d, r in shocks(s)); T = []
    for d, k, r in E:
        i = b.index.searchsorted(d, "right")
        if T and i < T[-1][0] + 5: T[-1][2].append(k); continue
        T.append([i, d, [k], r])
    T = [t for t in T if t[0] + 5 <= len(b)]; x = np.array([result(b, t[0], 5) for t in T]); before = np.array([b.close.iloc[t[0] - 1] / b.close.iloc[t[0] - 6] - 1 for t in T])
    for t, y, z in zip(T, x, before): print(f"{t[1].date()} {' + '.join(t[2]):28s} traffic {t[3]:4.0%} of usual | 5 days before {z:+6.1%} | trade {y:+6.1%}")
    rng = np.random.default_rng(1); year = np.array([b.index[t[0]].year for t in T]); allx = np.array([result(b, i, 5) for i in range(len(b))]); ok = ~np.isnan(allx) & (b.index >= "2019-03-01"); pool = {y: allx[ok & (b.index.year == y)] for y in set(year)}
    deal = np.array([np.mean([rng.choice(pool[y]) for y in year]) for _ in range(DEALS)]); beats = (x.mean() > deal).mean(); less = np.delete(x, x.argmax()).mean()
    print(f"\n{len(x)} trades | average {x.mean():+.2%} | without the best {less:+.2%} | right {np.mean(x > 0):.0%} | random days {deal.mean():+.2%} | beats {beats:.1%} | 5 days before {before.mean():+.2%}")
    print("VERDICT:", "PASSED" if len(x) >= 10 and x.mean() > 0 and less > 0 and beats >= .95 else "NOT PASSED"); print(f"$50 in every trade, one after the other: ${50 * np.prod(1 + x):.2f}; holding BNO since the first: ${50 * b.close.iloc[-1] / b.open.iloc[T[0][0]]:.2f}")
    print("\nshown, decides nothing")
    for t in px:
        I = [px[t].index.searchsorted(u[1], "right") for u in T]; L = [px[t].index.searchsorted(u[1] + pd.Timedelta(days=10), "right") for u in T]
        print(t, " | ".join(f"{h} days {np.nanmean([result(px[t], i, h) for i in I]):+.2%}" for h in (1, 5, 10)), f"| 10 days late, 5 days {np.nanmean([result(px[t], i, 5) for i in L]):+.2%}")
    for k in P:
        m = [y for t, y in zip(T, x) if k in t[2]]; print(f"{k:14s} {len(m)} trades" + (f", average {np.mean(m):+.2%}" if m else ""))
