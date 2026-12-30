"""Real ship tracks of US waters (NOAA / Marine Cadastre, public domain), thinned to what we need: one line per big tanker and hour.
python results/ships/fetch.py <year> <out folder> [workers]     resumable: a day that is there already is skipped. About 300 MB are read per day and 100 kB kept."""
import sys, tempfile, time, zipfile
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import pandas as pd, requests
URL = "https://coast.noaa.gov/htdata/CMSP/AISDataHandler/{0:%Y}/AIS_{0:%Y_%m_%d}.zip"
COLS = ["MMSI", "BaseDateTime", "LAT", "LON", "SOG", "COG", "VesselName", "VesselType", "Status", "Length", "Width", "Draft", "Cargo"]

def big_tankers(z):
    keep = []
    for c in pd.read_csv(z.open(z.namelist()[0]), chunksize=1_000_000, usecols=COLS):
        c = c[c.VesselType.between(80, 89) & (c.Length >= 219) & (c.Width >= 40)]
        c = c.assign(hour=c.BaseDateTime.str[:13])
        keep.append(c.sort_values("BaseDateTime").drop_duplicates(["MMSI", "hour"]))
    return pd.concat(keep).sort_values("BaseDateTime").drop_duplicates(["MMSI", "hour"]).drop(columns="hour")

def day(d, out):
    f = Path(out) / f"{d}.csv.gz"
    if f.exists(): return
    for attempt in range(4):
        try:
            with tempfile.TemporaryFile() as t:
                with requests.get(URL.format(d), stream=True, timeout=60) as r:
                    if r.status_code == 404: print(d, "not there", flush=True); return
                    r.raise_for_status()
                    for b in r.iter_content(1 << 20): t.write(b)
                k = big_tankers(zipfile.ZipFile(t))
            tmp = f.with_suffix(".part"); k.to_csv(tmp, index=False, compression="gzip"); tmp.rename(f)
            return
        except Exception as e:
            print(d, "try", attempt + 1, type(e).__name__, str(e)[:100], flush=True); time.sleep(10 * (attempt + 1))

if __name__ == "__main__":
    y, out, n = int(sys.argv[1]), sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 3
    Path(out).mkdir(parents=True, exist_ok=True)
    days = [date(y, 1, 1) + timedelta(days=i) for i in range((date(y + 1, 1, 1) - date(y, 1, 1)).days)]
    with ProcessPoolExecutor(n) as p: list(p.map(day, days, [out] * len(days)))
    print(y, "days there:", len(list(Path(out).glob("*.csv.gz"))), flush=True)
