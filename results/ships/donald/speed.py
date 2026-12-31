"""Jeffrey's question: the live feed turns "speed not known" into 0 knots, so such a ship lies still. NOAA's files keep it as unknown, which the exam read as moving. Does it matter?
python results/ships/donald/speed.py   Used-up years 2023 to 2025 only."""
import os, sys, tempfile, numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(H)); import berths, check
e = pd.read_csv(H / "donald/eia.csv", parse_dates=["week"]).set_index("week"); ref = check.moored(berths.load())
d = pd.concat([pd.read_csv(H / f"tracks_{y}.csv.xz", low_memory=False) for y in (2023, 2024, 2025)]); d["SOG"] = d.SOG.fillna(102.3); R = {}
for name in ("as in the exam", "as the live feed reads it"):
    if name != "as in the exam": print(f"speed not known: {np.mean(d.SOG >= 102.3):.3%} of all rows"); d.loc[d.SOG >= 102.3, "SOG"] = 0.
    f = os.path.join(tempfile.mkdtemp(), "x.csv"); d.to_csv(f, index=False); q = check.year(e, f, "2023-02-03", "2025-12-26", ref)["net_sea"]; os.remove(f); R[name] = q
    print(f"{name:26} {len(q)} weeks, J3 misses by {(q.ship - q.off).abs().mean():.1f}, right side {np.mean(np.sign(q.ship) == np.sign(q.off)):.1%}")
x = (R["as in the exam"].ship - R["as the live feed reads it"].ship).abs(); print(f"the ships' part of J3 moves by {x.mean():.1f} on average, at most {x.max():.0f}; more than 10 in {np.sum(x > 10)} weeks")
