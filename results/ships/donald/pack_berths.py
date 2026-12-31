"""What the app needs from the learning year 2022, without the big track file.   python results/ships/donald/pack_berths.py  -> tankerwatch/analytics/berths_2022.json"""
import sys, json, numpy as np
from pathlib import Path
H = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(H)); import check; from berths import load
r = check.moored(load()); r["dir"], r["bbl"] = check.direction(r, r), check.barrels(r); v = r[r.ch.abs() >= 2]; d = load()
f = lambda x: np.floor(x / .25).astype(int); c = set(zip(f(r.lat), f(r.lon)))
out = dict(about="Berths of 2022: [lat, lon, 1 loaded or -1 unloaded, ship]. cells: quarter degrees with a stop, and their neighbours. middle: usual cargo in thousand barrels.",
           votes=[[round(float(a), 5), round(float(b), 5), int(np.sign(z)), int(s)] for a, b, z, s in zip(v.lat, v.lon, v.ch, v.ship)],
           cells=sorted({(int(a + i), int(b + j)) for a, b in c for i in (-1, 0, 1) for j in (-1, 0, 1)}),
           middle={k: {str(q): float(z) for q, z in g.droplevel(0).dropna().items()} for k, g in r[r.dir != 0].groupby([check.size(r.W), "dir"], observed=True).bbl.median().groupby(level=0, observed=True)})
p = H.parents[1] / "tankerwatch" / "analytics" / "berths_2022.json"; p.write_text(json.dumps(out, separators=(",", ":"))); print(len(v), "votes,", len(out["cells"]), "cells,", p.stat().st_size // 1000, "kB", out["middle"])
