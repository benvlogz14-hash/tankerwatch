"""Does the price move at 10:30 New York time, when the number comes out? Hourly USO of the last two years (all Yahoo keeps), EIA numbers from www.eia.gov.
python results/ships/money/hour.py      written before it was run; surprise as in ceiling.py; cost 0.10 % per round trip"""
import re, sys, tempfile, requests, numpy as np, pandas as pd
from pathlib import Path
rng = np.random.default_rng(7); UA = {"User-Agent": "Mozilla/5.0"}
sys.path.insert(0, str(Path(__file__).parent.parent / "donald")); from eia import week as report, get, BASE
from concurrent.futures import ThreadPoolExecutor
cache = Path(tempfile.gettempdir()) / "tw_eia_reports"; cache.mkdir(exist_ok=True)
def one(d):                                                                    # d = the Wednesday; a week with another day (holiday) is simply not there
    try: return report(d.year, d.strftime("%Y_%m_%d"), cache)
    except Exception: return None
L = sorted(set(re.findall(r"/archive/20\d\d/(20\d\d_\d\d_\d\d)/wpsr", get(BASE).decode("latin-1")))); days = [d for d in pd.to_datetime(L, format="%Y_%m_%d") if d >= pd.Timestamp("2024-09-01") and d.weekday() == 2]
with ThreadPoolExecutor(4) as ex_: got = [x for x in ex_.map(one, days) if x]
f = pd.DataFrame(got); f.index = pd.to_datetime(f.week); f = f.sort_index(); print(len(f), "Wednesday reports of", len(days), "- weeks", f.index[0].date(), "to", f.index[-1].date()); im, ex, st = f.imports.astype(float), f.exports.astype(float), f.stocks.astype(float)
s = pd.DataFrame({"net imports": im - ex, "stocks": st.diff().where(st.index.to_series().diff() == pd.Timedelta(days=7))}).dropna(); z = -(s - s.shift(1).rolling(13, min_periods=8).mean()); z = z.dropna()
r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/USO?interval=60m&range=730d", headers=UA, timeout=60).json()["chart"]["result"][0]; q = r["indicators"]["quote"][0]
p = pd.DataFrame(dict(o=q["open"], c=q["close"]), index=pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert("America/New_York")).dropna(); hol = set(p.index.strftime("%Y-%m-%d")); rows = []
for w in z.index:
    d = w + pd.Timedelta(days=5); D = d.strftime("%Y-%m-%d"); x = p[p.index.strftime("%Y-%m-%d") == D]; b = x[x.index.strftime("%H:%M") == "10:30"]          # ordinary weeks: Wednesday 10:30; weeks moved by a holiday are left out below
    mon = pd.bdate_range(w + pd.Timedelta(days=3), d).strftime("%Y-%m-%d")
    if len(b) and all(m in hol for m in mon): rows.append((w, b.o.iloc[0], b.c.iloc[0], x.c.iloc[-1], x.o.iloc[0]))
t = pd.DataFrame(rows, columns="week at1030 at1130 close open".split()).set_index("week"); z = z.loc[t.index]; print(len(t), "ordinary Wednesdays", t.index[0].date(), "to", t.index[-1].date())
R = {"open to 10:30 (before)": t.at1030 / t.open - 1, "10:30 to 11:30": t.at1130 / t.at1030 - 1, "10:30 to close": t.close / t.at1030 - 1}
for n in z:
    print("KNOWING", n.upper())
    for k, v in R.items():
        sg = np.where(z[n] > 0, 1, -1); m = (sg * v).mean(); print(f"  {k:24} right side {np.mean((v > 0) == (z[n] > 0)):.0%} | {m*1e4-10:+4.0f} a trade after cost, both ways | moves together {np.corrcoef(z[n], v)[0,1]:+.2f} | beats {np.mean([(rng.permutation(sg) * v.to_numpy()).mean() < m for _ in range(5000)]):.0%} of dealt copies")
print("size of the usual move: 10:30 to 11:30 %.2f %%, open to 10:30 %.2f %%" % (100 * R["10:30 to 11:30"].abs().mean(), 100 * R["open to 10:30 (before)"].abs().mean()))
