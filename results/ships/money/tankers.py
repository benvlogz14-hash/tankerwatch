"""M3: do longer ways for tankers pay in the shares of tanker companies? One rule, written before it was run.   python results/ships/money/tankers.py
Fact: tanker cargo round the Cape as a share of Cape + Suez + Bab el-Mandeb (IMF PortWatch, 7-day sums). Longer way = more ships needed.
Rule: every Friday, if the share of the week that ended 7 days earlier (PortWatch comes out late) is above its own 13-week average, own the basket the next week, else cash.
Basket: FRO, DHT, TNK, NAT, INSW, STNG in equal parts, dividends counted, 0.15 % a side. Buying only.
Rivals: holding the basket; the basket's own 100-day average. Copies: the signal slid along the years by 5 weeks or more.
Mark: more money than BOTH rivals and better than 99 % of the slid copies. Otherwise closed. Also shown: total tanker cargo through the straits, same rule (does not decide)."""
import requests, numpy as np, pandas as pd
UA = {"User-Agent": "Mozilla/5.0"}; U = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0/query"; rows = []
while True:
    j = requests.get(U, params=dict(where="portname IN ('Cape of Good Hope','Suez Canal','Bab el-Mandeb Strait')", outFields="date,portname,capacity_tanker", orderByFields="ObjectId", resultOffset=len(rows), resultRecordCount=1000, f="json"), timeout=60).json()
    f = [x["attributes"] for x in j["features"]]; rows += f
    if not f: break
d = pd.DataFrame(rows); d["date"] = pd.to_datetime(d.date, unit="ms") if pd.api.types.is_numeric_dtype(d.date) else pd.to_datetime(d.date); t = d.pivot_table(index="date", columns="portname", values="capacity_tanker", aggfunc="sum").asfreq("D").fillna(0).rolling(7).sum(); print(t.index[0].date(), t.index[-1].date(), dict(t.mean().round()))
def price(s):
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?period1=1514764800&period2=1798700000&interval=1d", headers=UA, timeout=60).json()["chart"]["result"][0]
    return pd.Series(r["indicators"]["adjclose"][0]["adjclose"], pd.to_datetime(r["timestamp"], unit="s").normalize(), name=s)
P = pd.concat([price(s) for s in "FRO DHT TNK NAT INSW STNG".split()], axis=1).ffill().dropna(); day = P.pct_change().mean(axis=1); I = (1 + day.fillna(0)).cumprod(); fri = I.resample("W-FRI").last(); fr = pd.Series(fri).pct_change().shift(-1); above = (I > I.rolling(100).mean()).resample("W-FRI").last()
def money(on, r): on = on.astype(float); return 1000 * np.cumprod(1 + on * r - .0015 * np.abs(np.diff(on, prepend=0)))
for name, x in {"longer way (decides)": t["Cape of Good Hope"] / t.sum(axis=1), "all tanker cargo": t.sum(axis=1)}.items():
    w = x.reindex(fri.index - pd.Timedelta(days=7)); w.index = fri.index; s = (w > w.shift(1).rolling(13).mean()).where(w.shift(13).notna()); q = pd.concat([s.rename("s"), fr.rename("r"), above.rename("a")], axis=1).dropna(); on, r, a = q.s.to_numpy(bool), q.r.to_numpy(), q.a.to_numpy(bool)
    m = money(on, r); h = money(np.ones(len(r), bool), r); av = money(a, r); sl = [money(np.roll(on, k), r)[-1] for k in range(5, len(r) - 5)]; fall = lambda v: (1 - v / np.maximum.accumulate(v)).max(); b = np.mean(np.array(sl) < m[-1]); y = q.index.year
    print(f"{name}: {len(q)} weeks {q.index[0].date()} to {q.index[-1].date()} | $1,000 -> rule {m[-1]:,.0f} (worst fall {fall(m):.0%}, in the market {on.mean():.0%}) | holding {h[-1]:,.0f} ({fall(h):.0%}) | 100-day average {av[-1]:,.0f} ({fall(av):.0%}) | beats {b:.1%} of slid copies" + ("" if "decides" not in name else "  -> " + ("PASSED" if m[-1] > max(h[-1], av[-1]) and b >= .99 else "NOT PASSED")))
    print("   by year, rule / holding:", ", ".join(f"{k} {np.prod(1 + on[y == k] * r[y == k]) - 1:+.0%}/{np.prod(1 + r[y == k]) - 1:+.0%}" for k in sorted(set(y))))
