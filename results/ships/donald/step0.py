"""Step 0: count the gas (LNG) carriers that left each US terminal per week, and compare with the EIA's printed list (lng_2022.csv). Written before the tracks were seen.
python results/ships/donald/step0.py <folder with the 2022 files>        without a folder: only the made-up test and what a blind guess would score
Left = the last hour a ship lay still (under 0.5 knots) within 3 km of the terminal, after at least 8 such hours. Their week runs Thursday to Wednesday, New York time."""
import glob, sys
import numpy as np, pandas as pd
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent)); from visits import gas
HERE = Path(__file__).parent
PLACES = {"Sabine Pass": (29.748, -93.870), "Cameron": (30.037, -93.330), "Corpus Christi": (27.885, -97.270), "Freeport": (28.940, -95.310),
          "Calcasieu Pass": (29.775, -93.340), "Cove Point": (38.402, -76.387), "Elba Island": (32.085, -80.997)}      # from the map, to be checked
KM, HOURS = 3, 8

def calls(d):
    out = []
    for name, (lat, lon) in PLACES.items():
        q = d[(d.SOG < 0.5) & (np.hypot((d.LAT - lat) * 111.2, (d.LON - lon) * 111.2 * np.cos(np.radians(lat))) < KM)].sort_values(["MMSI", "BaseDateTime"])
        n = (q.groupby("MMSI").BaseDateTime.diff() > pd.Timedelta("24h")).groupby(q.MMSI).cumsum()
        g = q.groupby([q.MMSI, n.rename("n")]).agg(left=("BaseDateTime", "max"), hours=("BaseDateTime", "size"), length=("Length", "median"), width=("Width", "median"), depth_in=("Draft", "first"), depth_out=("Draft", "last"), name=("VesselName", "first"))
        out.append(g[g.hours >= HOURS].reset_index().assign(place=name))
    return pd.concat(out, ignore_index=True)

def compare(c, official):
    local = c.left.dt.tz_localize("UTC").dt.tz_convert("America/New_York").dt.tz_localize(None).dt.normalize()
    c = c.assign(week_to=local + pd.to_timedelta((2 - local.dt.weekday) % 7, unit="D"))
    mine = c.pivot_table(index="week_to", columns="place", values="MMSI", aggfunc="size", fill_value=0).reindex(index=official.index, columns=list(PLACES), fill_value=0)
    return mine

def score(mine, official, text):
    off = mine.sum(axis=1) - official["all"]; one = (mine - official[list(PLACES)]).abs()
    print(f"{text}: all terminals together: exact {np.mean(off == 0):.0%}, within 1 {np.mean(off.abs() <= 1):.0%}, within 2 {np.mean(off.abs() <= 2):.0%} | one terminal, one week: exact {np.mean(one.to_numpy() == 0):.0%}, within 1 {np.mean(one.to_numpy() <= 1):.0%} | year {mine.to_numpy().sum()} against {official['all'].sum()}")

if __name__ == "__main__":
    o = pd.read_csv(HERE / "lng_2022.csv", parse_dates=["week_to"]).set_index("week_to")
    b = o[list(PLACES)].rolling(4).mean().shift(1).round().dropna(); score(b, o.loc[b.index], "blind (average of the 4 weeks before)")
    rng = np.random.default_rng(1)                                            # honest counting with a clock that differs by some hours
    for clock in (6, 12, 24):
        r = []
        for _ in range(300):
            t = np.concatenate([w.value + rng.uniform(-6, 1, int(n)) * 864e11 for w, n in o["all"].items()]) + rng.normal(size=o["all"].sum()) * clock * 36e11
            k = np.histogram(t, bins=[*(o.index - pd.Timedelta("6D")).asi8 * (864e11 / (pd.Timedelta("1D").value) if o.index.unit == "ns" else 1000), 9e18])[0]; r.append(np.abs(k - o["all"]) [:-1])
        r = np.array(r); print(f"perfect counting, their clock and ours {clock} hours apart: within 1 {np.mean(r <= 1):.0%}, within 2 {np.mean(r <= 2):.0%}")
    if len(sys.argv) > 1:
        d = pd.concat([pd.read_csv(f, parse_dates=["BaseDateTime"]) for f in sorted(glob.glob(sys.argv[1] + "/*.csv.gz"))], ignore_index=True)
        c = calls(d); c["shape"] = gas(c.length, c.width); print(c.groupby("place").agg(calls=("MMSI", "size"), ships=("MMSI", "nunique"), gas_shape=("shape", "mean")).round(2).to_string())
        m = compare(c, o); score(m, o, "\nour count"); print(pd.concat([m.sum().rename("ours"), o[list(PLACES)].sum().rename("EIA")], axis=1).to_string())
        c.to_csv(sys.argv[2] if len(sys.argv) > 2 else HERE / "calls.csv", index=False)
