"""Day files of fetch.py -> the one tracks file that is counted and scored. Positions are rounded to three decimals (about 100 m), as in the learning file of 2022.
python results/ships/pack.py <folder of day files> <year>     writes results/ships/tracks_<year>.csv.xz and prints its fingerprint. Nothing is counted here."""
import glob, hashlib, sys, pandas as pd
from pathlib import Path
COLS = ["MMSI", "BaseDateTime", "LAT", "LON", "SOG", "COG", "VesselName", "IMO", "VesselType", "Status", "Length", "Width", "Draft", "Cargo"]
def pack(files):
    d = pd.concat([pd.read_csv(f, low_memory=False) for f in files], ignore_index=True)[COLS]
    d["hour"] = d.BaseDateTime.str[:13]; d = d.sort_values(["MMSI", "BaseDateTime"], kind="stable").drop_duplicates(["MMSI", "hour"]).drop(columns="hour")
    return d.assign(LAT=d.LAT.round(3), LON=d.LON.round(3)).reset_index(drop=True)
if __name__ == "__main__":
    files = sorted(glob.glob(sys.argv[1] + "/*.csv.gz")); out = Path(__file__).parent / f"tracks_{sys.argv[2]}.csv.xz"; assert not out.exists(), "is there already"
    d = pack(files); d.to_csv(out, index=False); print(len(files), "days,", len(d), "lines,", d.MMSI.nunique(), "ships,", d.BaseDateTime.min(), "to", d.BaseDateTime.max(), "| sha256", hashlib.sha256(out.read_bytes()).hexdigest())
