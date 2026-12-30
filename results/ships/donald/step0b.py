"""Step 0, second try at the same terminals. What was wrong with step0.py is in TRIED.md (S0d). Three changes, written after looking at 2022, so 2022 proves nothing about them; 2021 does:
1. A stay is measured by the clock (first to last sighting, 8 hours or more, one of them lying still), not by the number of hours heard: many ships fall silent at the pier.
2. A silence of up to 48 hours (was 24) does not cut a stay in two.   3. Freeport: 1.5 km instead of 3, because the propane pier is 2.2 km from the gas pier.
python results/ships/donald/step0b.py <tracks file or folder of day files> <year>      it reads gas carriers at gas piers only and says nothing about oil
Mark for 2021, set before the year was opened: the whole year within 5 % of the EIA, and all terminals together within 2 ships in 80 % of the weeks (2022 gives 2 % and 96 %)."""
import glob, os, sys
import numpy as np, pandas as pd
from pathlib import Path
HERE = Path(__file__).parent; sys.path[:0] = [str(HERE), str(HERE.parent)]
from step0 import PLACES, compare, score
from berths import sizes

def calls(d):
    out = []
    for name, (lat, lon) in PLACES.items():
        q = d[np.hypot((d.LAT - lat) * 111.2, (d.LON - lon) * 111.2 * np.cos(np.radians(lat))) < (1.5 if name == "Freeport" else 3)].sort_values(["MMSI", "BaseDateTime"])
        q = q.assign(n=(q.groupby("MMSI").BaseDateTime.diff() > pd.Timedelta("48h")).groupby(q.MMSI).cumsum(), still=q.BaseDateTime.where(q.SOG < .5))
        g = q.groupby(["MMSI", "n"]).agg(left=("still", "max"), first=("BaseDateTime", "min"), last=("BaseDateTime", "max"), length=("Length", "median"), width=("Width", "median"))
        out.append(g[g.left.notna() & (g["last"] - g["first"] >= pd.Timedelta("8h"))].reset_index().assign(place=name))
    c = pd.concat(out, ignore_index=True)                                     # a ship without a size counts, unless it is known to be short or wide
    return c[~(c.length < 262) & ~((c.width >= 44) & (c.length < 280)) & ~(c.width > 55)]

if __name__ == "__main__":
    f, y = sys.argv[1], sys.argv[2]; o = pd.read_csv(HERE / f"lng_{y}.csv", parse_dates=["week_to"]).set_index("week_to")
    files = sorted(glob.glob(f + "/*.csv.gz")) if os.path.isdir(f) else [f]
    d = sizes(pd.concat([pd.read_csv(x, parse_dates=["BaseDateTime"], low_memory=False) for x in files], ignore_index=True))
    first = d.BaseDateTime.min() + pd.Timedelta("10D"); o = o[(o.index >= first) & (o.index <= d.BaseDateTime.max())]
    heard = d.groupby(d.BaseDateTime.dt.normalize()).size(); print(f"{y}: {len(heard)} days in the file, thinnest day {heard.min() / heard.median():.0%} of a normal one")
    c = calls(d); m = compare(c, o); score(m, o, "our count")
    k = compare(c[c.length.notna()], o); print(f"of these with a known length: {k.to_numpy().sum()}")
    print(pd.concat([m.sum().rename("ours"), o[list(PLACES)].sum().rename("EIA")], axis=1).assign(off=lambda t: (t.ours / t.EIA - 1).map("{:+.0%}".format)).to_string())
    off = (m.sum(axis=1) - o["all"]).abs(); year = m.to_numpy().sum() / o["all"].sum() - 1
    print(f"whole year {year:+.1%}, within 2 in {np.mean(off <= 2):.0%} of {len(o)} weeks  ->  {'sound' if abs(year) <= .05 and np.mean(off <= 2) >= .8 else 'NOT SOUND'}")
