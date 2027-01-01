"""What must a ship feed give us? The years 2023 to 2025 (already used up) made poorer: fewer looks, no depth. Nothing here changes the rule or the record.   python results/live/feed_need.py
J3's miss against the official number, and the share of 8-week stretches in which the gas ship count (the app's own test of its ears) holds."""
import os, sys, tempfile, numpy as np, pandas as pd
from pathlib import Path
R = Path(__file__).resolve().parents[2]; D = R / "results/ships/donald"; sys.path[:0] = [str(R), str(D), str(D.parent)]
import berths, check, step0b; from step0 import compare; from tankerwatch.analytics.gas_count import WEEKS, judge
e = pd.read_csv(D / "eia.csv", parse_dates=["week"]).set_index("week"); ref = check.moored(berths.load()); Y = (2023, 2024, 2025)
d = pd.concat([pd.read_csv(D.parent / f"tracks_{y}.csv.xz", low_memory=False) for y in Y], ignore_index=True); depth = d.Draft.copy()
h = ((pd.to_datetime(d.BaseDateTime) - pd.Timestamp("2020-01-01")).dt.total_seconds() // 3600).astype(int)
o = pd.concat([pd.read_csv(D / f"lng_{y}.csv", parse_dates=["week_to"]) for y in Y]).set_index("week_to")["2023-01-12":]
def oil(keep, draft):
    f = os.path.join(tempfile.mkdtemp(), "x.csv"); d.assign(Draft=draft)[keep].to_csv(f, index=False); q = check.year(e, f, "2023-02-03", "2025-12-26", ref)["net_sea"]; os.remove(f)
    return (q.ship - q.off).abs().mean(), np.mean(np.sign(q.ship) == np.sign(q.off)), q.avg13.mean()
def gas(keep):
    c = step0b.calls(berths.sizes(d[keep].assign(BaseDateTime=lambda x: pd.to_datetime(x.BaseDateTime)))); c = c[(c.length >= 262) & c.width.notna()]; m = compare(c, o).sum(axis=1)
    return m.sum() / o["all"].sum() - 1, np.mean([judge(m[i:i + WEEKS].to_dict(), o["all"][i:i + WEEKS].to_dict())[0] for i in range(len(o) - WEEKS + 1)])
print(f"{'':44} J3 misses by  right side  gas ships   mark holds")
for n in (1, 2, 3, 4, 6, 8):
    for start in sorted({0, n // 2}):
        k = h % n == start; (a, b, c), (g, s) = oil(k, depth), gas(k); print(f"one look every {n} h, from hour {start:<18} {a:7.0f} {b:12.1%} {g:+10.1%} {s:10.0%}", flush=True)
for n in (1, 2, 4):
    a, b, _ = oil(h % n == 0, depth * np.nan); print(f"one look every {n} h, depth never told{'':9} {a:7.0f} {b:12.1%}", flush=True)
print(f"the 13-week average alone{'':20} {c:6.0f}")
