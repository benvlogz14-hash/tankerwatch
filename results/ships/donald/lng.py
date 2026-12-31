"""A test with a known answer: how many gas (LNG) carriers left each US terminal, week by week. The EIA prints the count every Thursday (Thursday to Wednesday).
python results/ships/donald/lng.py 2022   -> lng_2022.csv. If our count from the tracks does not match this, the counting is wrong, not the idea."""
import csv, re, sys, urllib.error, urllib.request
from datetime import date, timedelta
from pathlib import Path
N = dict(zip("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(1, 20)), none=0)
TENS = {"twenty": 20, "thirty": 30, "forty": 40}
def word(w):
    if w.isdigit(): return int(w)
    a, _, b = w.lower().replace(" ", "-").partition("-")
    return TENS[a] + (N[b] if b else 0) if a in TENS else N[a]
PLACES = ("Sabine Pass", "Cameron", "Corpus Christi", "Freeport", "Calcasieu Pass", "Cove Point", "Elba Island")
y = int(sys.argv[1]); d = date(y, 1, 1) + timedelta(days=(3 - date(y, 1, 1).weekday()) % 7); out = []
while d.year == y:
    try:
        t = urllib.request.urlopen(f"https://www.eia.gov/naturalgas/weekly/archivenew_ngwu/{d:%Y/%m_%d}/", timeout=40).read().decode("utf-8", "replace")
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]*>|&nbsp;", " ", t))
        m = re.search(r"([A-Z][a-z]+(?:[- ][a-z]+)?) (?:LNG vessels|liquefied natural gas \(LNG\) vessels|vessels) ?\((.*?)\)", t)
        if not m: m = re.search(r"([A-Z][a-z]+(?:[- ][a-z]+)?) LNG vessels with a combined.{0,250}?L\.P\.:(.*?)(?:Vessels arriving|Rig Count|$)", t)       # the wording since May 2025
        if not m: print(d, "no sentence found")
        else:
            r = dict(week_to=d - timedelta(days=1), all=word(m[1]), **dict.fromkeys(PLACES, 0)); left = m[2]
            for p in PLACES:                                       # "five each from Cameron and Corpus Christi": the last count said before the place
                said = re.findall(r"\b(\d+|" + "|".join(N) + r")\b", left.split(p)[0], re.I)
                if p in left and said: r[p] = word(said[-1])
            new = re.findall(r"\b(\d+|" + "|".join(N) + r")\b", left.split("Plaquemines")[0], re.I) if "Plaquemines" in left else []
            r["all"] -= word(new[-1]) if new else 0                     # a new terminal since December 2024, not in our list of places: 'all' = the seven we count
            r["adds_up"] = sum(r[p] for p in PLACES) == r["all"]; out.append(r)
            if not r["adds_up"]: print(m[0])
    except urllib.error.HTTPError as e: print(d, e.code)
    d += timedelta(days=7)
with open(Path(__file__).parent / f"lng_{y}.csv", "w", newline="") as f: w = csv.DictWriter(f, out[0]); w.writeheader(); w.writerows(out)
print(len(out), "weeks,", sum(r["all"] for r in out), "ships; does not add up:", [str(r["week_to"]) for r in out if not r["adds_up"]])
