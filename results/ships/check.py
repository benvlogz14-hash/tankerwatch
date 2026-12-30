"""The locked rule J3 on a year it was not built on. Berth votes and middle cargo sizes come from tracks_2022.csv.xz only, never from the year that is scored.
python results/ships/check.py <eia.csv> <tracks file or folder of day files> <first week> <last week>      once per unbroken run of weeks; a run over several years: tracks_2023.csv.xz+tracks_2024.csv.xz
More than one year gives the verdict; the marks are in LOCK2.md
Self-test: with the 2022 file and 2022-02-04 2022-12-23 it must give what luck.py gives (net 680, exports 547, sea 250), and net_sea 616.
net_sea = imports by sea minus exports, so without Canada. It decides. The tracks file is made by pack.py."""
import sys, glob, os, tempfile, numpy as np, pandas as pd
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
def year(e, f, first, last, ref):
    """per official number: the ships' swing, the official number and the four rivals, all as distance from the 13-week average"""
    if os.path.isdir(f): d = pd.concat([pd.read_csv(x, low_memory=False) for x in sorted(glob.glob(f + "/*.gz"))]); d.to_csv(f + "/all.csv", index=False); f += "/all.csv"
    if "+" in f:
        d = pd.concat([pd.read_csv(x, low_memory=False) for x in f.split("+")]); f = os.path.join(tempfile.mkdtemp(), "all.csv"); d.to_csv(f, index=False)
    w, e, V, out = weekly(moored(load(f)), ref).assign(net_sea=lambda x: x.net), e.assign(net_sea=e.sea - e.exports), slice(first, last), {}
    for k in w:
        y = e[k][:last]; a13 = y.shift(1).rolling(13).mean(); g = dict(avg13=a13, last_week=y.shift(1), last_year=y.shift(52), avg4=y.shift(1).rolling(4).mean())
        out[k] = pd.concat([(.5 * (w[k] - w[k].shift(1).rolling(13, min_periods=4).mean())).rename("ship"), (y - a13).rename("off")] + [(v - y).abs().rename(n) for n, v in g.items()], axis=1, sort=True)[V].dropna(subset=["ship", "off"])
    return out
def score(k, q, text):
    ship, off = q.ship.to_numpy(), q.off.to_numpy(); me = np.abs(ship - off).mean(); riv = q.iloc[:, 2:].mean(); rng = np.random.default_rng(1)
    deal = np.mean([np.abs(rng.permutation(ship) - off).mean() > me for _ in range(5000)])
    print(f"{text} {k:8} {len(off)} weeks: ships miss {me:.0f} | " + ", ".join(f"{n} {v:.0f}" for n, v in riv.items()) + f" | beats {deal:.1%} of dealt copies"); return me, riv, deal
if __name__ == "__main__":
    e = pd.read_csv(sys.argv[1], parse_dates=["week"]).set_index("week"); ref = moored(load()); A = [sys.argv[i:i + 3] for i in range(2, len(sys.argv), 3)]; Y = [year(e, *a, ref) for a in A]
    Q = {k: pd.concat([y[k] for y in Y]) for k in Y[0]}; years = sorted(set(Q["net_sea"].index.year))
    for n in years:
        r = {k: score(k, q[q.index.year == n], n) for k, q in Q.items()}["net_sea"]
        print(f"   {n} net_sea: {'better' if r[0] < r[1].avg13 else 'NOT better'} than the 13-week average")
    if len(years) > 1:
        me, riv, deal = {k: score(k, q, "all") for k, q in Q.items()}["net_sea"]
        print("VERDICT (net_sea, all weeks):", "PASSED" if me < riv.min() and deal >= .99 else "NOT PASSED")
