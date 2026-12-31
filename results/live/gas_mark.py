"""How often does the app's mark for the gas ships (8 weeks, total within 10 %, 5 weeks within 2) hold with good ears, and with bad ones?   python results/live/gas_mark.py
Tracks of 2023 to 2025, gas ships only. Bad ears are made by taking a pier away, or by losing a share of all visits."""
import sys, numpy as np, pandas as pd
from pathlib import Path
R = Path(__file__).resolve().parents[2]; D = R / "results/ships/donald"; sys.path[:0] = [str(R), str(D), str(D.parent)]
import step0b; from step0 import compare; from berths import sizes; from tankerwatch.analytics.gas_count import WEEKS, judge
d = sizes(pd.concat([pd.read_csv(D.parent / f"tracks_{y}.csv.xz", parse_dates=["BaseDateTime"], low_memory=False) for y in (2023, 2024, 2025)], ignore_index=True))
o = pd.concat([pd.read_csv(D / f"lng_{y}.csv", parse_dates=["week_to"]) for y in (2023, 2024, 2025)]).set_index("week_to")["2023-01-12":]; c = step0b.calls(d); c = c[(c.length >= 262) & c.width.notna()]
def share(c):
    m = compare(c, o).sum(axis=1); return np.mean([judge(m[i:i + WEEKS].to_dict(), o["all"][i:i + WEEKS].to_dict())[0] for i in range(len(o) - WEEKS + 1)])
print(f"{len(c)} visits, {len(o)} weeks. Share of all stretches of {WEEKS} weeks that are called sound:"); print(f"  as heard {share(c):.0%}")
for p in o.columns[1:8]: print(f"  without {p:15} ({o[p].sum() / o['all'].sum():.0%} of the ships) {share(c[c.place != p]):.0%}")
rng = np.random.default_rng(1)
for q in (.05, .1, .2, .3): print(f"  {q:.0%} of all visits lost {np.mean([share(c[rng.random(len(c)) > q]) for _ in range(40)]):.0%}")
