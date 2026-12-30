"""Real ship tracks of US waters (NOAA / Marine Cadastre, public domain), thinned to what we need: one line per big tanker and hour.
python results/ships/fetch.py <year> <out folder> [workers]     resumable: a day that is there already is skipped. About 300 MB are read per day and 100 kB kept."""
import io, sys, tempfile, time, zipfile
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import pandas as pd, requests
URL = "https://coast.noaa.gov/htdata/CMSP/AISDataHandler/{0:%Y}/AIS_{0:%Y_%m_%d}.zip"
URL2 = "https://noaaocm.blob.core.windows.net/ais/csv2/csv{0:%Y}/ais-{0:%Y-%m-%d}.csv.zst"      # all of 2024 and 2025 (NOAA InPort record 77594); needs: pip install zstandard
NEW = dict(mmsi="MMSI", imo="IMO", base_date_time="BaseDateTime", latitude="LAT", longitude="LON", sog="SOG", cog="COG", vessel_name="VesselName", vessel_type="VesselType", status="Status",
           length="Length", width="Width", draft="Draft", cargo="Cargo")
COLS = ["MMSI", "IMO", "BaseDateTime", "LAT", "LON", "SOG", "COG", "VesselName", "VesselType", "Status", "Length", "Width", "Draft", "Cargo"]

NUM = [c for c in COLS if c not in ("IMO", "BaseDateTime", "VesselName")]

def chunks(t, new):
    if new:
        import zstandard
        t.seek(0); f = io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(t, read_across_frames=True), encoding="utf-8")
        for c in pd.read_csv(f, chunksize=1_000_000, usecols=list(NEW)): c = c.rename(columns=NEW)[COLS]; yield c.assign(BaseDateTime=c.BaseDateTime.str.replace(" ", "T"))
    else:
        z = zipfile.ZipFile(t); yield from pd.read_csv(z.open(z.namelist()[0]), chunksize=1_000_000, usecols=COLS)

def big_tankers(cs):
    """A size left empty does not throw a tanker out any more (version 1 did, and lost about one gas carrier in ten): such ships stay in with an empty size,
    and whoever reads the file looks it up on another day of the same ship. Long, wide ships with an empty or odd type (0, 90-99) stay in too.
    Second result: ships that come with neither type nor length. Nobody knows what they are that day; known.py picks the big tankers out by their number later."""
    keep, blank = [], []; known = Path(__file__).parent / "known_ships.csv"; known = set(pd.read_csv(known).MMSI) if known.exists() else set()      # January to March 2021: a third of the ships come with nothing but their number
    one = lambda c: c.assign(hour=c.BaseDateTime.str[:13]).sort_values("BaseDateTime").drop_duplicates(["MMSI", "hour"])
    for c in cs:
        for v in NUM: c[v] = pd.to_numeric(c[v], errors="coerce")               # nine days of 2023 have broken lines with words in the number columns
        c = c.dropna(subset=["MMSI", "LAT", "LON"]).astype({"MMSI": "int64"})
        L, W, T = c.Length.where(c.Length > 0), c.Width.where(c.Width > 0), c.VesselType.fillna(0)
        k = (T.between(80, 89) & ~(L < 219) & ~(W < 40)) | (((T == 0) | (T >= 90)) & (L >= 219) & (W >= 40)) | c.MMSI.isin(known)
        keep.append(one(c[k])); blank.append(one(c[~k & (T == 0) & L.isna() & c.MMSI.between(201_000_000, 775_999_999)]))
    return tuple(one(pd.concat(x)).drop(columns="hour") for x in (keep, blank))

def day(d, out):
    f = Path(out) / f"{d}.csv.gz"
    if f.exists(): return
    new = d.year >= 2024; side = Path(out) / "blank"; side.mkdir(exist_ok=True)
    for attempt in range(4):
        try:
            with tempfile.TemporaryFile() as t:
                with requests.get((URL2 if new else URL).format(d), stream=True, timeout=60) as r:
                    if r.status_code == 404: print(d, "not there", flush=True); return
                    r.raise_for_status()
                    for b in r.iter_content(1 << 20): t.write(b)
                k, blank = big_tankers(chunks(t, new))
            blank.to_csv(side / f"{d}.csv.gz", index=False, compression="gzip")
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
