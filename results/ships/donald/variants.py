"""Four variants of J3 on the practice year 2022, each fixed in TRIED.md before it was scored.   python results/ships/donald/variants.py"""
import inspect, sys
import numpy as np, pandas as pd
from pathlib import Path
HERE = Path(__file__).parent; sys.path.insert(0, str(HERE.parent)); import berths, check
US = ("303", "338", "366", "367", "368", "369"); V = slice("2022-02-04", "2022-12-23")
def stops48():
    s = inspect.getsource(berths.stops); assert s.count('np.timedelta64(24, "h")') == 1
    space = dict(vars(berths)); exec(s.replace('np.timedelta64(24, "h")', 'np.timedelta64(48, "h")'), space); return space["stops"]
def load(flag, deep):
    d = berths.sizes(pd.read_csv(berths.H / "tracks_2022.csv.xz", low_memory=False)); d["t"] = pd.to_datetime(d.BaseDateTime); d.loc[d.Draft <= 0, "Draft"] = np.nan
    d = d[d.VesselType.between(80, 89) & (d.Length >= 219) & (d.Width >= 40)]; gas = ((d.Length >= 280) & (d.Width <= 55)) | ((d.Length >= 262) & (d.Width < 44))
    if deep: gas &= ~(d.groupby("MMSI").Draft.transform("max") > 13.7)
    if flag: gas |= d.MMSI.astype(str).str[:3].isin(US)
    return d[~gas].sort_values(["MMSI", "t"])
def off(flag=False, deep=False, hole=False):
    """per week and number: how far the ships' guess is off, and how far the 13-week average is"""
    s = (stops48() if hole else berths.stops)(load(flag, deep)); s["ch"] = s.after - s.before; b = s[s.moored > .5].reset_index(drop=True); w = check.weekly(b, b); out = {}
    for k in w:
        y = E[k][:V.stop]; a13 = y.shift(1).rolling(13).mean(); out[k] = (.5 * (w[k] - w[k].shift(1).rolling(13, min_periods=4).mean()) + a13 - y)[V].dropna(); out[k + "13"] = (a13 - y)[V].reindex(out[k].index)
    return pd.DataFrame(out).abs(), len(b), b.ship.nunique()
if __name__ == "__main__":
    E = pd.read_csv(HERE / "eia.csv", parse_dates=["week"]).set_index("week"); rng = np.random.default_rng(1); base = None
    for name, k in (("J3", {}), ("V1 US flag out", dict(flag=True)), ("V2 deep gas shapes are oil", dict(deep=True)), ("V3 silence up to 48 h", dict(hole=True)), ("V4 all three", dict(flag=True, deep=True, hole=True))):
        o, n, ships = off(**k); base = o if base is None else base; assert len(o) == len(base)
        ix = np.array([np.concatenate([(np.arange(4) + x) % len(o) for x in rng.integers(0, len(o), len(o) // 4 + 1)])[:len(o)] for _ in range(5000)])
        better = {q: np.mean(o[q].to_numpy()[ix].mean(1) < base[q].to_numpy()[ix].mean(1)) for q in ("net", "exports", "sea")}
        print(f"{name:27} {n} stays, {ships} ships | miss: " + ", ".join(f"{q} {o[q].mean():.0f} (13 weeks {o[q + '13'].mean():.0f}" + (f", better than J3 in {better[q]:.0%})" if k else ")") for q in ("net", "exports", "sea")))
