"""Berths -> barrels per EIA week -> against the official numbers. Practice year only.   python results/ships/weekly.py <eia.csv>
Each berth stop gets a direction: from its own typed depth (2 m or more), else from other ships at the same berth (3+ votes, 80 %), else none.
Barrels: change of depth x length x width x 0.9 x 1.025 x 7.33; without a typed change the middle value of ships of the same width that did type it.
Same ship, same direction, less than 5 days apart = one cargo. Loaded cargoes count when the ship leaves the berth, unloaded ones when it leaves too."""
import sys, numpy as np, pandas as pd
from berths import load, stops, near
def cargoes():
    s = stops(load()); s["ch"] = s.after - s.before; b = s[s.moored > .5].reset_index(drop=True)
    N = near(b); known = (b.ch.abs() >= 2).to_numpy(); up = (b.ch >= 2).to_numpy(); other = b.ship.to_numpy()[:, None] != b.ship.to_numpy()[None]
    votes = (N & other & known[None]).sum(1); share = (N & other & (known & up)[None]).sum(1) / np.maximum(votes, 1)
    b["dir"] = np.where(known, np.where(up, 1, -1), np.where((votes >= 3) & (share >= .8), 1, np.where((votes >= 3) & (share <= .2), -1, 0)))
    b["bbl"] = np.where(known, b.ch.abs() * b.L * b.W * .9 * 1.025 * 7.33 / 1000, np.nan)          # thousand barrels
    size = pd.cut(b.W, [0, 45, 52, 99], labels=["Aframax", "Suezmax", "VLCC"]); mid = b.groupby([size, "dir"], observed=True).bbl.median(); print(mid.round(0).unstack().to_string())
    b["typed"] = known; b["bbl"] = [x if x == x else mid.get((z, q), np.nan) for x, z, q in zip(b.bbl, size, b.dir)]
    b = b[b.dir != 0].sort_values(["ship", "a"]); g = b.groupby("ship"); same = (g.dir.shift() == b.dir) & ((b.a - g.b.shift()) < pd.Timedelta(days=5))
    b["cargo"] = (~same).cumsum(); return b.groupby("cargo").agg(ship=("ship", "first"), t=("b", "last"), dir=("dir", "first"), typed=("typed", "max"), bbl=("bbl", "max"), lat=("lat", "first"), lon=("lon", "first"))
if __name__ == "__main__":
    c = cargoes(); e = pd.read_csv(sys.argv[1], parse_dates=["week"]).set_index("week")[:"2022-12-31"]
    ny = c.t.dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None) - pd.Timedelta(hours=7)
    c["week"] = (ny + pd.to_timedelta((4 - ny.dt.weekday) % 7, "D")).dt.normalize(); c.loc[(ny.dt.weekday == 4), "week"] += pd.Timedelta(days=7)   # after Friday 7:00 = next week
    w = pd.DataFrame({k: c[c.dir == d].groupby("week")[v].agg(f) for k, d, v, f in (("out_n", 1, "bbl", "size"), ("in_n", -1, "bbl", "size"), ("out", 1, "bbl", "sum"), ("in", -1, "bbl", "sum"))}).fillna(0)
    w["out"] /= 7; w["in"] /= 7; w["net_s"] = w["in"] - w["out"]; w["net_n"] = w.in_n - w.out_n; e["net_sea"] = e.sea - e.exports
    print(f"\n{len(c)} cargoes, {c.typed.mean():.0%} with a typed change. A week on average: loaded {w.out['2022'].mean():,.0f}, unloaded {w['in']['2022'].mean():,.0f} thousand barrels a day; EIA: exports {e.exports['2022'].mean():,.0f}, imports by sea {e.sea['2022'].mean():,.0f}")
    dev = lambda x: x - x.shift(1).rolling(4).mean(); W = slice("2022-01-07", "2022-12-23")
    print("\nHow well do the ships move with the official number (swing around the 4-week average; 1 = perfectly, 0 = not at all; chance alone reaches 0.28 in 1 of 20)")
    for name, s, t in (("exports, barrels", "out", "exports"), ("exports, ships", "out_n", "exports"), ("imports by sea, barrels", "in", "sea"), ("imports by sea, ships", "in_n", "sea"), ("net, barrels", "net_s", "net"), ("net, ships", "net_n", "net")):
        x = pd.concat([w[s].shift(k).rename(k) for k in (-1, 0, 1)], axis=1); r = {k: dev(x[k])[W].corr(dev(e[t])[W]) for k in x}
        lv = w[s][W].corr(e[t][W]); print(f"  {name:25} ships a week early {r[1]:+.2f} | same week {r[0]:+.2f} | a week late {r[-1]:+.2f} | plain level {lv:+.2f}")
    print("\nAverage miss, thousand barrels a day (weeks 2022-02-04 to 2022-12-23)"); V = slice("2022-02-04", "2022-12-23")
    for s, t in (("out", "exports"), ("in", "sea"), ("net_s", "net")):
        y = e[t]; a4, a13 = y.shift(1).rolling(4).mean(), y.shift(1).rolling(13).mean(); m = lambda g: (g - y)[V].abs().mean()
        print(f"  {t:8} 4-week {m(a4):4.0f} | 13-week {m(a13):4.0f} | ships: 4-week + half {m(a4 + .5 * dev(w[s])):4.0f} | 13-week + half {m(a13 + .5 * (w[s] - w[s].shift(1).rolling(13, min_periods=4).mean())):4.0f}")
