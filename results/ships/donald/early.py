"""W1: how many days before the official number is J3 good? W2: do waiting ships come before weak exports? Practice year 2022 only, no price. Fixed in TRIED.md before it was run.
python results/ships/donald/early.py"""
import sys
import numpy as np, pandas as pd
from pathlib import Path
HERE = Path(__file__).parent; sys.path.insert(0, str(HERE.parent)); import berths, check
V = slice("2022-02-04", "2022-12-23"); BOX = {"Houston": (28.6, 29.6, -95.3, -94.0), "Corpus Christi": (27.3, 28.1, -97.4, -96.4)}
E = pd.read_csv(HERE / "eia.csv", parse_dates=["week"]).set_index("week"); swing = lambda y: y - y.shift(1).rolling(13, min_periods=4).mean()
def as_of(d, ref, week, cut):
    """barrels per day of this EIA week, from what was heard until ``cut`` (UTC)"""
    q = d[(d.t > week - pd.Timedelta("25D")) & (d.t <= cut)]; s = berths.stops(q); last = q.groupby("MMSI").t.max(); s = s[s.b < s.ship.map(last)]        # still lying there, or never heard again: has not left
    s["ch"] = s.after - s.before; b = s[s.moored > .5].reset_index(drop=True); w = check.weekly(b, ref); return w.reindex([week]).fillna(0).iloc[0]
def early():
    d = berths.load(); ref = check.moored(d); full = check.weekly(ref, ref); weeks = pd.date_range("2021-12-31", "2022-12-23", freq="7D"); rng = np.random.default_rng(1); y = E.net[:V.stop]; a13 = y.shift(1).rolling(13).mean()
    base = (a13 - y)[V].abs(); ix = np.array([np.concatenate([(np.arange(4) + x) % len(base) for x in rng.integers(0, len(base), len(base) // 4 + 1)])[:len(base)] for _ in range(5000)])
    print(f"W1. net, {len(base)} weeks of 2022, average miss in thousand barrels a day. 13-week average {base.mean():.0f}")
    def show(text, w):
        m = (.5 * swing(w) + a13 - y)[V].abs(); print(f"  {text:44} {m.mean():.0f} | better than the 13-week average in {np.mean(m.to_numpy()[ix].mean(1) < base.to_numpy()[ix].mean(1)):.0%} | goes with the official swing {np.corrcoef(swing(w)[V], (y - a13)[V])[0, 1]:+.2f}")
    show("J3 as locked, everything known later", full.net)
    for back, name in ((2, "Sunday after"), (1, "Saturday after"), (0, "Friday, the week is over"), (-1, "Thursday"), (-2, "Wednesday"), (-3, "Tuesday"), (-4, "Monday")):
        show(f"{name}, {5 - back} days before the number", pd.Series({w: as_of(d, ref, w, w + pd.Timedelta(days=back, hours=12)).net for w in weeks}))
def waiting():
    d = berths.load(); d = d[(d.SOG < .7) & (d.Status != 5)]; ny = d.t.dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None) - pd.Timedelta(hours=7)
    d["week"] = (ny + pd.to_timedelta((4 - ny.dt.weekday) % 7, "D")).dt.normalize(); d.loc[ny.dt.weekday == 4, "week"] += pd.Timedelta(days=7)
    n = pd.DataFrame({k: d[d.LAT.between(a, b) & d.LON.between(c, e)].groupby("week").size() / 168 for k, (a, b, c, e) in BOX.items()}).fillna(0); n["both"] = n.sum(axis=1); n = n["2021-12-10":V.stop]
    ref = check.moored(berths.load()); ours = check.weekly(ref, ref).exports; print("\nW2. ships waiting on average:", ", ".join(f"{k} {n[k].mean():.0f} (from {n[k].min():.0f} to {n[k].max():.0f})" for k in n))
    y = {"official exports": swing(E.exports[:"2022-12-30"]), "our count of leaving barrels": swing(ours)}
    for k in ("both", "Houston", "Corpus Christi"):
        for text, z in y.items():
            for lag in (0, 1, 2):
                q = pd.concat([swing(n[k]).rename("w"), z.shift(-lag).rename("z")], axis=1)[V].dropna(); w, v = q.w.to_numpy(), q.z.to_numpy(); r = np.corrcoef(w, v)[0, 1]; sl = [np.corrcoef(np.roll(w, j), v)[0, 1] for j in range(3, len(w) - 2)]
                print(f"  {k:15} -> {text:29} {('same week', 'one week later', 'two weeks later')[lag]:16} {r:+.2f}, lower than {np.mean(np.array(sl) > r):.0%} of slid copies" + ("   <- decides" if (k, text, lag) == ("both", "official exports", 1) else ""))
if __name__ == "__main__": early(); waiting()
