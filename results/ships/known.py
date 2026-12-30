"""Before packing: tankers that came with nothing but their number on some days are put back into those days. Counts nothing, opens no oil number.
python results/ships/known.py <new folder> <folder of 2023> <folder of 2024> <folder of 2025>     writes <new folder>/<year>/<day>.csv.gz; the downloads stay as they are. Then pack.py on each year."""
import sys
from pathlib import Path
import pandas as pd

def known(folders):
    k = set(pd.read_csv(Path(__file__).parent / "known_ships.csv").MMSI)
    for d in folders:
        for f in Path(d).glob("*.csv.gz"): k |= set(pd.read_csv(f, usecols=["MMSI"]).MMSI)
    return k

def put_back(day, blank, k):
    b = blank[blank.MMSI.isin(k)]
    return (pd.concat([day, b]) if len(b) else day).sort_values(["MMSI", "BaseDateTime"], kind="stable"), len(b), b.MMSI.nunique()

if __name__ == "__main__":
    out, folders = Path(sys.argv[1]), [Path(x) for x in sys.argv[2:]]; k = known(folders); print("ship numbers known:", len(k))
    for d in folders:
        n = days = 0
        for f in sorted(d.glob("*.csv.gz")):
            side = d / "blank" / f.name; day = pd.read_csv(f, low_memory=False); to = out / f.name[:4]; to.mkdir(parents=True, exist_ok=True)
            if side.exists(): day, m, _ = put_back(day, pd.read_csv(side, low_memory=False), k); n += m
            day.to_csv(to / f.name, index=False, compression="gzip"); days += 1
        print(d.name, days, "days,", n, "lines put back,", sum((d / "blank" / f.name).exists() for f in d.glob("*.csv.gz")), "days with a side file")
