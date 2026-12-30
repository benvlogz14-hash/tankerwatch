"""The locked rule J3 on a year it was not built on. Berth votes and middle cargo sizes come from tracks_2022.csv.xz only, never from the year that is scored.
python results/ships/check.py <eia.csv> <tracks file or folder of day files> <first week> <last week>
Self-test: with the 2022 file and 2022-02-04 2022-12-23 it must give what luck.py gives (net 680, exports 547, sea 250)."""
import sys, glob, os, numpy as np, pandas as pd
from berths import load, stops, sizes, H
def moored(d): s = stops(d); s["ch"] = s.after - s.before; return s[s.moored > .5].reset_index(drop=True)
def direction(b, ref):
    """1 loaded, -1 unloaded, 0 unknown: own typed depth first, else the other ships at the same berth in the learning year (3+ votes, 80 %)."""
    la, lo, ra, ro = (np.radians(x.to_numpy()) for x in (b.lat, b.lon, ref.lat, ref.lon)); N = 6371 * np.hypot(la[:, None] - ra[None], (lo[:, None] - ro[None]) * np.cos(la[:, None])) <= 3
    use = N & (b.ship.to_numpy()[:, None] != ref.ship.to_numpy()[None]) & (ref.ch.abs() >= 2).to_numpy()[None]; votes = use.sum(1); share = (use & (ref.ch >= 2).to_numpy()[None]).sum(1) / np.maximum(votes, 1)
    return np.where(b.ch.abs() >= 2, np.sign(b.ch), np.where((votes >= 3) & (share >= .8), 1, np.where((votes >= 3) & (share <= .2), -1, 0))).astype(int)
size = lambda W: pd.cut(W, [0, 45, 52, 99], labels=["Aframax", "Suezmax", "VLCC"])
barrels = lambda b: (b.ch.abs() * b.L * b.W * .9 * 1.025 * 7.33 / 1000).where(b.ch.abs() >= 2)
def weekly(b, ref):
    b, ref = b.assign(dir=direction(b, ref), bbl=barrels(b)), ref.assign(dir=direction(ref, ref), bbl=barrels(ref)); mid = ref.groupby([size(ref.W), "dir"], observed=True).bbl.median()
    b["bbl"] = [x if x == x else mid.get((z, q), np.nan) for x, z, q in zip(b.bbl, size(b.W), b.dir)]; b = b[b.dir != 0].sort_values(["ship", "a"]); g = b.groupby("ship")
    b["cargo"] = (~((g.dir.shift() == b.dir) & ((b.a - g.b.shift()) < pd.Timedelta(days=5)))).cumsum(); c = b.groupby("cargo").agg(t=("b", "last"), dir=("dir", "first"), bbl=("bbl", "max"))
    ny = c.t.dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None) - pd.Timedelta(hours=7); c["week"] = (ny + pd.to_timedelta((4 - ny.dt.weekday) % 7, "D")).dt.normalize(); c.loc[ny.dt.weekday == 4, "week"] += pd.Timedelta(days=7)
    s = c.pivot_table(index="week", columns="dir", values="bbl", aggfunc="sum").fillna(0) / 7; return pd.DataFrame(dict(net=s[-1] - s[1], exports=s[1], sea=s[-1]))
if __name__ == "__main__":
    e = pd.read_csv(sys.argv[1], parse_dates=["week"]).set_index("week"); f, V = sys.argv[2], slice(sys.argv[3], sys.argv[4]); ref = moored(load())
    if os.path.isdir(f): d = pd.concat([pd.read_csv(x, low_memory=False) for x in sorted(glob.glob(f + "/*.gz"))]); d.to_csv(f + "/all.csv", index=False); f += "/all.csv"
    w = weekly(moored(load(f)), ref); rng = np.random.default_rng(1)
    for k in w:
        y = e[k][:sys.argv[4]]; a13 = y.shift(1).rolling(13).mean(); ship = .5 * (w[k] - w[k].shift(1).rolling(13, min_periods=4).mean())[V]; ship, off = ship.align((y - a13)[V], join="inner"); ship, off = ship.to_numpy(), off.to_numpy()
        me = np.abs(ship - off).mean(); riv = {n: (g - y)[V].abs().mean() for n, g in dict(last_week=y.shift(1), last_year=y.shift(52), avg4=y.shift(1).rolling(4).mean(), avg13=a13).items()}
        deal = np.mean([np.abs(rng.permutation(ship) - off).mean() > me for _ in range(5000)]); ok = me < min(riv.values()) and deal >= .95
        print(f"{k:8} {len(off)} weeks: ships miss {me:.0f} | " + ", ".join(f"{n} {v:.0f}" for n, v in riv.items()) + f" | beats {deal:.1%} of dealt copies" + (f"  ->  {'PASSED' if ok else 'NOT PASSED'}" if k == "net" else ""))
