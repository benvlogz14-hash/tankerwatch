"""The exam of LOCK3.md, written before it can be run. It refuses, and shows no number, until all of 2026 is there.
python results/ships/donald/exam_2026.py results/ships/tracks_2026.csv.xz+results/ships/tracks_2026b.csv.xz      the first file is sealed and stays as it is, October to December come as a second one
python results/ships/donald/exam_2026.py practice      the same steps on 2025, which is used up and was part of the fitting: only shows that the script works"""
import hashlib, json, os, sys, tempfile, numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).parent; sys.path[:0] = [str(H), str(H.parent)]; import check; from berths import load; from blend import table
MARK, DEALS = .95, 5000
def ready(files, year, e, known):
    """what is still missing, looking at fingerprints, days and dates only"""
    out = [f"{f}: fingerprint not in FINGERPRINTS.md" for f in files if hashlib.sha256(Path(f).read_bytes()).hexdigest() not in known]
    have = set(pd.concat([pd.read_csv(f, usecols=["BaseDateTime"]).BaseDateTime.str[:10] for f in files])); gone = [d for d in pd.date_range(f"{year}-01-01", f"{year}-12-31").strftime("%Y-%m-%d") if d not in have]
    weeks = pd.date_range(f"{year}-01-01", f"{year}-12-28", freq="W-FRI"); n = int((~weeks.isin(e.dropna(subset=["sea", "exports"]).index)).sum())
    return out + ([f"{len(gone)} days without ships, first {gone[0]}, last {gone[-1]}"] if gone else []) + ([f"{n} of {len(weeks)} official numbers"] if n else []), weeks
def grade(q, w):
    off = q.off.to_numpy(); old = sum(w["blend"][k] * q[k].to_numpy() for k in ("one", "last", "four")); part = w["blend"]["ship"] * q.ship.to_numpy()
    miss = {"blend": np.abs(old + part - off).mean(), "plain": np.abs(sum(w["plain"][k] * q[k].to_numpy() for k in ("one", "last", "four")) - off).mean(), "J3": np.abs(q.ship - off).mean(), **q[["avg13", "last_week", "last_year", "avg4"]].mean()}
    rng = np.random.default_rng(1); luck = np.mean([np.abs(old + rng.permutation(part) - off).mean() > miss["blend"] for _ in range(DEALS)])
    return miss, luck, luck >= MARK and all(miss["blend"] < miss[k] for k in ("plain", "avg13", "last_week", "last_year", "avg4"))
if __name__ == "__main__":
    T = str(H.parent / "tracks_"); practice = sys.argv[1] == "practice"; year = 2025 if practice else 2026; files = [T + "2025.csv.xz"] if practice else sys.argv[1].split("+")
    e = pd.read_csv(H / "eia.csv", parse_dates=["week"]).set_index("week"); missing, weeks = ready(files, year, e, (H.parent / "FINGERPRINTS.md").read_text())
    if missing: sys.exit("NOT YET. Missing: " + "; ".join(missing) + ". No ship was counted and no number was compared.")
    q = table(e, "+".join([f"{T}{year - 1}.csv.xz", *files]), str(weeks[0].date()), str(weeks[-1].date()), check.moored(load())); assert len(q) == len(weeks), f"{len(q)} of {len(weeks)} weeks"
    miss, luck, ok = grade(q, json.loads((H / "blend.json").read_text())); print(f"{year}, {len(q)} weeks: " + ", ".join(f"{k} {v:.0f}" for k, v in miss.items()) + f" | beats {luck:.1%} of dealt copies"); print("PRACTICE, says nothing" if practice else "VERDICT: " + ("PASSED" if ok else "NOT PASSED"))
