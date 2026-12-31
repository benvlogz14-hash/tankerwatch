"""Daily prices (Yahoo, splits and dividends worked in) for the short tests, cut in two: until 2021 for trying things, from 2022 on sealed.
python results/shorts/data.py <folder for the open part> <folder for the sealed part>"""
import sys, time, requests, pandas as pd
from pathlib import Path
T = "USO BNO UCO SCO UNG BOIL KOLD UGA XLE XOP OIH VIXY UVXY SVXY SPY QQQ IWM TLT GLD SLV UUP FXI EEM HYG TNA TZA FAS FAZ ERX SOXL SOXS NUGT DUST GDX JETS XOM CVX FRO STNG DHT INSW TNK ^VIX ^VIX3M ^OVX CL=F BZ=F NG=F".split()
def get(t):
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{t}", params=dict(period1=1072915200, period2=int(time.time()), interval="1d", events="div,split"), headers={"User-Agent": "Mozilla/5.0"}, timeout=40); r.raise_for_status()
    x = r.json()["chart"]["result"][0]; q = x["indicators"]["quote"][0]; d = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close", "volume")}, index=pd.to_datetime(x["timestamp"], unit="s").normalize())
    a = pd.Series(x["indicators"].get("adjclose", [{}])[0].get("adjclose", q["close"]), index=d.index) / d.close
    d[["open", "high", "low", "close"]] = d[["open", "high", "low", "close"]].mul(a, axis=0); return d[~d.index.duplicated()].dropna(subset=["close"])
if __name__ == "__main__":
    for t in T:
        try: d = get(t)
        except Exception as e: print(t, "not there", type(e).__name__); continue
        n = t.replace("^", "_").replace("=", "_"); d[:"2021-12-31"].to_csv(Path(sys.argv[1]) / f"{n}.csv"); d["2022":].to_csv(Path(sys.argv[2]) / f"{n}.csv"); print(t, d.index[0].date(), len(d), "open part", len(d[:"2021-12-31"])); time.sleep(.3)
