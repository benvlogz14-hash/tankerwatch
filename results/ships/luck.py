"""Is the 2022 result of weekly.py luck? The ship weeks are dealt to other weeks 5,000 times, and shifted as a block. python results/ships/luck.py <eia.csv>"""
import sys, io, contextlib, numpy as np, pandas as pd
from weekly import cargoes
with contextlib.redirect_stdout(io.StringIO()): c = cargoes()
e = pd.read_csv(sys.argv[1], parse_dates=["week"]).set_index("week")[:"2022-12-31"]
ny = c.t.dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None) - pd.Timedelta(hours=7)
c["week"] = (ny + pd.to_timedelta((4 - ny.dt.weekday) % 7, "D")).dt.normalize(); c.loc[ny.dt.weekday == 4, "week"] += pd.Timedelta(days=7)
s = c.pivot_table(index="week", columns="dir", values="bbl", aggfunc="sum").fillna(0) / 7; w = pd.DataFrame(dict(exports=s[1], sea=s[-1], net=s[-1] - s[1]))
V = slice("2022-02-04", "2022-12-23"); rng = np.random.default_rng(1)
for k in w:
    y = e[k]; a4, a13 = y.shift(1).rolling(4).mean(), y.shift(1).rolling(13).mean(); ship = .5 * (w[k] - w[k].shift(1).rolling(13, min_periods=4).mean())[V]
    off = (y - a13)[V]; ship, off = ship.align(off, join="inner"); ship, off = ship.to_numpy(), off.to_numpy(); me = np.abs(ship - off).mean()
    deal = np.mean([np.abs(rng.permutation(ship) - off).mean() > me for _ in range(5000)]); roll = [np.abs(np.roll(ship, i) - off).mean() for i in range(1, len(ship))]
    h = len(off) // 2; gain = np.abs(off) - np.abs(ship - off)
    riv = {n: (g - y)[V].abs().mean() for n, g in dict(last=y.shift(1), year=y.shift(52), avg4=a4, avg13=a13).items()}
    print(f"{k:8} {len(off)} weeks: ships miss {me:.0f}, best simple guess {min(riv.values()):.0f}, closer than the 13-week average in {np.mean(gain > 0):.0%} of weeks | beats {deal:.1%} of dealt copies, {np.mean(np.array(roll) > me):.0%} of {len(roll)} shifted ones | gain first half {gain[:h].mean():+.0f}, second half {gain[h:].mean():+.0f}")
