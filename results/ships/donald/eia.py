"""The official oil numbers as they were FIRST published, from the EIA's archive of weekly reports. One line per week -> eia.csv
python results/ships/donald/eia.py [cache folder]      needs www.eia.gov, asks for each file once
published = the day of the report. Thousand barrels a day; stocks in million barrels. sea = imports without Canada (nearly all of Canada comes by pipe)."""
import csv, re, sys, tempfile, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
BASE = "https://www.eia.gov/petroleum/supply/weekly/archive/"; HERE = Path(__file__).parent
TOP = ("Canada", "Mexico", "Saudi Arabia", "Colombia", "Iraq", "Ecuador", "Brazil", "Russia", "Nigeria", "Venezuela")

def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=40) as r: return r.read()
        except Exception:
            if i == 3: raise
            time.sleep(3 * (i + 1))

def num(x):
    try: return float(x.replace(",", ""))
    except ValueError: return None                    # the EIA prints a sign for "none reported"

def table(y, d, t, cache):
    f = cache / f"{d}_{t}.csv"
    if not f.exists(): f.write_bytes(get(f"{BASE}{y}/{d}/csv/{t}.csv"))
    return list(csv.reader(f.read_bytes().decode("latin-1").splitlines()))

def week(y, d, cache, back=0):
    """back=1: the week before, as printed in the second column of the same report (for the reports that never came out)."""
    a, c = (table(y, d, t, cache) for t in ("table1", "table8"))
    flow = {}
    for r in a:
        if len(r) > 3 and re.match(r"\(\d+\)", r[1]): flow.setdefault(re.sub(r"\(\d+\)\s*", "", r[1]).strip(), num(r[2 + back]))
    stock = {r[0].strip(): num(r[1 + back]) for r in a if len(r) > 2 and r[0].startswith("Commercial (Ex")}
    col = next(i for i, h in enumerate(c[0]) if re.match(r"\d+/\d+/(20)?\d\d$", h)) + back
    land = {r[1].strip(): num(r[col]) for r in c if len(r) > col and r[0].startswith("Crude Imports By Country")}
    day = datetime.strptime(re.sub(r"/20(\d\d)$", r"/\1", a[0][1 + back].strip()), "%m/%d/%y").date()
    canada = land.get("Canada")
    return dict(week=day, published=d.replace("_", "-"), imports=flow["Imports"], exports=flow["Exports"], net=flow["Imports"] - flow["Exports"],
                canada=canada, sea=None if canada is None else flow["Imports"] - canada, stocks=next(iter(stock.values()), None), spr=flow.get("SPR Stock Change"),
                refineries=flow.get("Crude Oil Input to Refineries"), adjustment=flow.get("Adjustment"))

if __name__ == "__main__":
    cache = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()); cache.mkdir(parents=True, exist_ok=True)
    L = [x for x in sorted(set(re.findall(r"/archive/(20\d\d)/(20\d\d_\d\d_\d\d)/wpsr", get(BASE).decode("latin-1")))) if "2017" <= x[0] <= "2025"]
    with ThreadPoolExecutor(4) as p: R = list(p.map(lambda x: week(*x, cache), L))
    R = sorted({r["week"]: r for r in sorted(R, key=lambda r: r["published"], reverse=True)}.values(), key=lambda r: r["week"])
    for a, b in list(zip(R, R[1:])):                      # a report that never came out: the next one shows that week in its second column
        if (b["week"] - a["week"]).days == 14: R.append(week(b["published"][:4], b["published"].replace("-", "_"), cache, back=1))
    R.sort(key=lambda r: r["week"])
    with open(HERE / "eia.csv", "w", newline="") as f:
        w = csv.DictWriter(f, R[0]); w.writeheader(); w.writerows(R)
    gaps = [str(b["week"]) for a, b in zip(R, R[1:]) if (b["week"] - a["week"]).days != 7]
    print(len(R), "weeks", R[0]["week"], "to", R[-1]["week"], "| gaps before:", gaps or "none", "| empty:", {k: n for k in R[0] if (n := sum(r[k] is None for r in R))})
