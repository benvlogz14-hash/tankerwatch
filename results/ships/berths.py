"""The place as the witness: does a berth always load, or always unload? Practice data only.   python results/ships/berths.py
A stop = a tanker lying still (< 0.7 kn) for 8 hours or more within 2 km. Its direction is known when the typed depth differs by 2 m or more between
the last hours before the stop and up to 48 hours after it. Every direction is guessed from OTHER ships at stops within 3 km."""
import numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).parent
def sizes(d):
    """One type, length and width per ship: the commonest one it ever showed (by ship number, else by IMO number). Written before the repaired file was scored."""
    top = lambda q, k, v: q.dropna(subset=[k, v]).groupby(k)[v].agg(lambda z: z.mode().iloc[0])
    d = d.assign(Length=d.Length.where(d.Length > 0), Width=d.Width.where(d.Width > 0), VesselType=d.VesselType.where(d.VesselType > 0))
    for v in ("VesselType", "Length", "Width"):
        x = d.MMSI.map(top(d, "MMSI", v))
        if "IMO" in d: x = x.fillna(d.IMO.where(d.IMO.astype(str).str.contains(r"IMO[1-9]\d{6}")).map(top(d, "IMO", v)))
        d[v] = x
    return widths(d)
def widths(d):
    """NOAA leaves the width empty on every day of every year for many ships built about 2015 to 2018, so there is nothing to look up. Such a tanker gets the
    commonest width of the known tankers whose length is within 1 m of its own (known_sizes.csv: every tanker of six unfiltered days of 2019 to 2022, the narrow
    propane carriers too, which this file does not hold). Ships without any length stay out. Written before it was scored."""
    s = d[d.VesselType.between(80, 89)].drop_duplicates("MMSI"); k = pd.read_csv(H / "known_sizes.csv"); out = {}
    for m, L in s[(s.Length >= 219) & s.Width.isna()][["MMSI", "Length"]].itertuples(index=False):
        q = k.Width[(k.Length - L).abs() <= 1]
        if len(q): out[m] = q.mode().iloc[0]
    d["Width"] = d.Width.fillna(d.MMSI.map(out)); return d
def load(f=H / "tracks_2022.csv.xz"):
    d = sizes(pd.read_csv(f)); d["t"] = pd.to_datetime(d.BaseDateTime); d.loc[d.Draft <= 0, "Draft"] = np.nan
    d = d[d.VesselType.between(80, 89) & (d.Length >= 219) & (d.Width >= 40)]
    gas = ((d.Length >= 280) & (d.Width <= 55)) | ((d.Length >= 262) & (d.Width < 44))
    return d[~gas].sort_values(["MMSI", "t"])
def stops(d):
    out = []
    for m, x in d.groupby("MMSI"):
        t, la, lo, s, dr = x.t.to_numpy(), x.LAT.to_numpy(), x.LON.to_numpy(), x.SOG.to_numpy() < .7, x.Draft.to_numpy(); i, n = 0, len(x)
        while i < n:
            if not s[i]: i += 1; continue
            j = i
            while j + 1 < n and s[j + 1] and abs(la[j + 1] - la[i]) < .018 and abs(lo[j + 1] - lo[i]) < .02 and t[j + 1] - t[j] < np.timedelta64(24, "h"): j += 1
            if t[j] - t[i] >= np.timedelta64(8, "h"):
                a = dr[max(0, i - 6):i + 1]; k = np.searchsorted(t, t[j] + np.timedelta64(48, "h"), "right"); b = dr[j:k]
                w = x.Status.to_numpy()[i:j + 1]
                out.append(dict(ship=m, a=t[i], b=t[j], lat=np.median(la[i:j + 1]), lon=np.median(lo[i:j + 1]), W=x.Width.iloc[-1], L=x.Length.iloc[-1], before=a[-1] if len(a) else np.nan,
                                after=b[-1] if len(b) else np.nan, moored=np.mean(w == 5), hours=(t[j] - t[i]) / np.timedelta64(1, "h")))
            i = j + 1
    return pd.DataFrame(out)
def near(s, km=3):
    la, lo = np.radians(s.lat.to_numpy()), np.radians(s.lon.to_numpy())
    return 6371 * np.hypot(la[:, None] - la[None], (lo[:, None] - lo[None]) * np.cos(la[:, None])) <= km
if __name__ == "__main__":
    s = stops(load()); s["ch"] = s.after - s.before; berth = s[s.moored > .5].reset_index(drop=True)
    print(f"{len(s)} stops, {len(berth)} of them moored at a berth (the rest at anchor)")
    for name, q in (("berth", berth), ("anchor", s[s.moored <= .5])): print(f"  {name:7} deeper after {np.mean(q.ch >= 2):.0%}, lighter {np.mean(q.ch <= -2):.0%}, no change {np.mean(q.ch.abs() < 2):.0%}")
    N = near(berth); known = (berth.ch.abs() >= 2).to_numpy(); up = (berth.ch >= 2).to_numpy(); other = berth.ship.to_numpy()[:, None] != berth.ship.to_numpy()[None]
    votes = (N & other & known[None]).sum(1); share = np.where(votes > 0, (N & other & (known & up)[None]).sum(1) / np.maximum(votes, 1), np.nan)
    ok = known & (votes >= 3); right = (share[ok] > .5) == up[ok]
    print(f"known direction: {known.sum()} ({up.sum()} loaded, {(known & ~up).sum()} unloaded). Guessed from other ships at the same place: right {right.mean():.0%} of {ok.sum()}, always the commoner one {max(up[ok].mean(), 1 - up[ok].mean()):.0%}")
    clear = (votes >= 3) & ((share <= .2) | (share >= .8)); print(f"berth stops where the place gives a clear answer (3+ votes, 80%): {clear.sum()} of {len(berth)} = {clear.mean():.0%}")
    berth["share"], berth["votes"] = share, votes; berth["spot"] = berth.lat.round(1).astype(str) + " " + berth.lon.round(1).astype(str)
    g = berth.groupby("spot").agg(stops=("ship", "size"), loaded=("ch", lambda z: (z >= 2).sum()), unloaded=("ch", lambda z: (z <= -2).sum()), silent=("ch", lambda z: (z.abs() < 2).sum()))
    print(g.sort_values("stops", ascending=False).head(22).to_string())
