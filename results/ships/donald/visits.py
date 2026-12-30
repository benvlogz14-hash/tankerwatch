"""Ship tracks -> visits -> barrels per week. Written and tested on made-up ships (python results/ships/donald/visits.py), before any real track was seen.
A visit = all sightings of a ship with no hole longer than 5 days, wherever it was. Barrels that came in = on board when first seen - on board when last seen.
Added over all ships that is imports minus exports. A shuttle between a VLCC and the port ends as it began, so lightering is not counted twice."""
import glob
import numpy as np, pandas as pd
AWAY = pd.Timedelta("5D")
US = ("303", "338", "366", "367", "368", "369")
#                  shortest, narrowest, empty depth, full depth, barrels when full
CLASSES = (("VLCC", 300, 56, 9.5, 21.5, 2.0e6), ("SUEZMAX", 262, 44, 7.8, 16.5, 1.0e6), ("AFRAMAX", 219, 40, 7.2, 14.5, 0.70e6))

def gas(length, width):
    """LNG carriers by shape: long and slim. To be checked on the ships that call at the seven LNG terminals."""
    return ((length >= 280) & (width <= 55)) | ((length >= 262) & (width < 44))

def on_board(depth, name):
    """Barrels. An empty tanker is not at zero depth: it sails on sea water. So the count starts at the empty depth, not at the keel, and the plain
    'change in depth times size' would miss about a fifth of every full cargo (the sea water that comes in while the oil goes out)."""
    lo, hi, full = {c[0]: c[3:] for c in CLASSES}[name]
    return full * np.clip((depth - lo) / (hi - lo), 0, 1.05)

def load(folder, start=None, end=None):
    d = pd.concat([pd.read_csv(f, parse_dates=["BaseDateTime"]) for f in sorted(glob.glob(f"{folder}/*.csv.gz"))], ignore_index=True)
    return clean(d)

def clean(d):
    d = d.rename(columns={"BaseDateTime": "t", "MMSI": "ship", "Draft": "depth", "SOG": "speed"}).sort_values(["ship", "t"])
    d = d[~d.ship.astype(str).str.startswith(US)].copy()                      # US flag = Alaska oil and coastal trade
    size = d.groupby("ship")[["Length", "Width"]].transform("median")
    d = d[~gas(size.Length, size.Width)]; size = size.loc[d.index]
    d["kind"] = np.select([(size.Length >= c[1]) & (size.Width >= c[2]) for c in CLASSES], [c[0] for c in CLASSES], "")
    d = d[d.kind != ""]; hi = d.kind.map({c[0]: c[4] for c in CLASSES})
    d.loc[~d.depth.between(5, hi + 2), "depth"] = np.nan                       # 0 and typing mistakes
    return d

def visits(d):
    d = d.copy(); d["visit"] = (d.groupby("ship").t.diff() > AWAY).groupby(d.ship).cumsum()
    out = []
    for (ship, _), v in d.groupby(["ship", "visit"], sort=False):
        k = v.dropna(subset="depth")
        if k.empty: continue
        a, b, kind = k.depth.iloc[0], k.depth.iloc[-1], v.kind.iloc[0]
        slow = v[v.speed < 0.5]; move = k[k.depth.diff().abs() > 0.5]
        out.append(dict(ship=ship, kind=kind, first=v.t.iloc[0], last=v.t.iloc[-1], stopped=slow.t.iloc[0] if len(slow) else pd.NaT, changed=move.t.iloc[-1] if len(move) else pd.NaT,
                        depth_in=a, depth_out=b, bbl=float(on_board(a, kind) - on_board(b, kind))))
    return pd.DataFrame(out)

def weekly(v, start, end, lag_in=0, lag_out=0):
    """EIA weeks end on Friday 12:00 UTC (7:00 in New York). Imports on the day the ship first stopped, exports on the day it was last seen, both moved by a lag in days.
    Thousand barrels a day. A ship still here has not finished its visit: its depth today is the best we know."""
    v = v[(v["first"] < end)].copy(); day = pd.Timedelta("1D")
    v["when"] = np.where(v.bbl > 0, v.stopped.fillna(v["first"]) + lag_in * day, v["last"] + lag_out * day)
    fri = pd.date_range(start, end, freq="W-FRI"); cut = [fri[0] - 7 * day, *fri]
    v["week"] = pd.cut(pd.to_datetime(v.when), [c + pd.Timedelta("12h") for c in cut], labels=fri)
    g = lambda q: q.groupby("week", observed=False).bbl.sum() / 7000
    r = pd.DataFrame(dict(sea=g(v[v.bbl > 0]), exports=-g(v[v.bbl < 0]))); r["net_sea"] = r.sea - r.exports; return r

if __name__ == "__main__":
    T = pd.Timestamp("2022-03-05"); rows = []
    def ship(mmsi, length, width, plan):
        """plan: (from day, to day, depth, speed)"""
        for a, b, depth, speed in plan:
            for h in range(int(a * 24), int(b * 24)): rows.append(dict(MMSI=mmsi, BaseDateTime=T + pd.Timedelta(hours=h), Length=length, Width=width, Draft=depth, SOG=speed))
    ship(1, 333, 60, [(0, 1, 21.5, 11), (1, 3, 15.5, 0), (3, 4, 9.5, 9)])              # VLCC, lightered at sea: 2.0 million in
    ship(2, 250, 44, [(0, 1, 7.2, 8), (1, 2, 14.5, 9), (2, 3, 14.5, 0), (3, 5, 7.2, 8)])  # the shuttle between that VLCC and the port: nothing
    ship(3, 274, 48, [(1, 2, 7.8, 13), (2, 4, 7.8, 0), (4, 5, 16.5, 12)])               # comes empty, leaves full: 1.0 million out
    ship(4, 295, 46, [(1, 2, 9.4, 15), (2, 3, 9.4, 0), (3, 4, 11.5, 15)])               # LNG carrier: not oil
    ship(366000005, 274, 48, [(0, 2, 16.5, 12), (2, 3, 7.8, 0)])                         # US flag, Alaska: not an import
    ship(6, 250, 44, [(0, 3, 14.5, 13)])                                                 # sails past, touches nothing
    ship(7, 250, 44, [(0, 2, 14.5, 9), (2, 3, 0, 0), (3, 5, 7.2, 12)])                   # no depth for a day: 0.7 million in
    ship(7, 250, 44, [(12, 13, 14.5, 9), (13, 15, 7.2, 0)])                              # and back a week later: a second visit
    v = visits(clean(pd.DataFrame(rows))); w = weekly(v, pd.Timestamp("2022-03-11"), pd.Timestamp("2022-03-18"))
    print(v[["ship", "kind", "depth_in", "depth_out", "bbl"]].to_string()); print(w.round(0).to_string())
    got = v.groupby("ship").bbl.sum().round(-3).to_dict()
    assert got == {1: 2.0e6, 2: 0, 3: -1.0e6, 6: 0, 7: 1.4e6}, got
    assert np.allclose(w * 7, [[2700, 1000, 1700], [700, 0, 700]]), w * 7
    print("made-up ships: all counted right")
