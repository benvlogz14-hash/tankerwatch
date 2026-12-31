"""lng.py stops in January 2026: the EIA ended its weekly gas page then. The count goes on in a new 'supplement'. Same table as lng_2025.csv, read with the app's own reader.
python results/ships/donald/lng_2026.py  -> lng_2026.csv. Gas ships only, no price, no oil number."""
import csv, json, subprocess, sys, urllib.request
from datetime import date, datetime
from pathlib import Path
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H.parents[2])); from tankerwatch.analytics.gas_count import PIERS, SITE, parse
get = lambda u: urllib.request.urlopen(u, timeout=40).read().decode("utf-8", "replace"); d = json.loads(get(SITE + "content/release_dates.json")); f = H / "lng_2026.csv"
if not f.exists(): subprocess.run([sys.executable, str(H / "lng.py"), "2026"], check=True)                  # the three old pages of January
rows = [r for r in csv.DictReader(open(f)) if r["week_to"] <= "2026-01-21"]
P = {p["data-week-ending"]: "archive/" + p["release-date"].replace("-", "/") + "/" for p in d["past-publications"]} | {datetime.strptime(d["data-week-ending"], "%B %d, %Y").date().isoformat(): ""}
for w in sorted(P):
    try: n = parse(get(f"{SITE}{P[w]}content/bullets_lng_1.html")); n = {p: n[p] for p in PIERS}; rows.append(dict(week_to=w, all=sum(n.values()), **n, adds_up=True))
    except Exception as e: print(w, e)
with open(f, "w", newline="") as o: x = csv.DictWriter(o, ["week_to", "all", *PIERS, "adds_up"]); x.writeheader(); x.writerows(rows)
print(len(rows), "weeks,", sum(int(r["all"]) for r in rows), "ships, first", rows[0]["week_to"], "last", rows[-1]["week_to"])
