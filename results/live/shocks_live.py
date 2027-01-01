"""Two leftovers of results/shocks, watched on new days only, with pretend money. Called by collect.py every night. Never trades.
A: Bab el-Mandeb alarms, 5 trading days. B: alarms at all six passages, 10 trading days. Both BNO, same alarm rule and cost as in results/shocks.
Bought at the first open after the night the alarm was SEEN (PortWatch is days late), one trade at a time. Judged at 30 finished trades each, not before."""
import json, sys; from datetime import datetime, timezone; from pathlib import Path; import numpy as np, pandas as pd
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H.parent / "shocks")); import shocks as K
START = pd.Timestamp("2026-12-28"); RULES = {"A": (["Bab el-Mandeb"], 5), "B": (list(K.P), 10)}
def trades(j, b):
    out = {}
    for n, (where, hold) in RULES.items():
        free, L = 0, []
        for a in sorted((a for a in j["alarms"] if a["passage"] in where), key=lambda a: a["seen"]):
            i = b.index.searchsorted(pd.Timestamp(a["seen"][:10]), "right")      # seen in the night (UTC date): first open of a later date
            if i < free or i >= len(b): continue
            r = K.result(b, i, hold); free = i + hold; L.append({"passage": a["passage"], "bought": str(b.index[i].date()), "result": None if np.isnan(r) else round(float(r), 4)})
        out[n] = L
    return out
def main():
    f = H / "shocks_live.json"; j = json.loads(f.read_text()) if f.exists() else {"alarms": []}; now = datetime.now(timezone.utc).isoformat(timespec="seconds"); S = {k: K.ships(n) for k, n in K.P.items()}
    known = {(a["passage"], a["day"]) for a in j["alarms"]}
    for k, s in S.items():
        for d, r in K.shocks(s):
            last = max((pd.Timestamp(a["day"]) for a in j["alarms"] if a["passage"] == k), default=None)
            if d >= START and (k, str(d.date())) not in known and (last is None or (d - last).days > 30): j["alarms"].append({"passage": k, "day": str(d.date()), "traffic": round(float(r), 2), "seen": now})
    j["ships_until"] = str(max(s.index[-1] for s in S.values()).date()); j["trades"] = trades(j, K.prices("BNO")); f.write_text(json.dumps(j, indent=1))
    for n, L in j["trades"].items(): R = [t["result"] for t in L if t["result"] is not None]; print(f"shock watch {n}: {len(j['alarms'])} alarms in all, {len(R)} finished trades" + (f", win {np.mean(np.array(R) > 0):.0%}, average {np.mean(R):+.2%}" if R else ""), "| ships until", j["ships_until"])
if __name__ == "__main__": main()
