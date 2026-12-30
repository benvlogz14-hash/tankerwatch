"""The Thursday line on 2021, a side look after the year was opened. Decides nothing.   python results/ships/donald/early_2021.py"""
import sys; from pathlib import Path; H = Path(__file__).parent; sys.path[:0] = [str(H), str(H.parent)]
import pandas as pd,numpy as np,early,berths,check
from early import E,swing,as_of
d=berths.load(berths.H/"tracks_2021.csv.xz"); ref=check.moored(berths.load()); weeks=pd.date_range("2021-01-08","2021-11-26",freq="7D"); V=slice("2021-02-05","2021-11-26")
F=pd.DataFrame({w:as_of(d,ref,w,w-pd.Timedelta(hours=12)) for w in weeks}).T
print("2021, standing on the Thursday, 6 days before the number (side look, decides nothing)")
for k in ("net","exports","sea"):
    y=E[k][:V.stop]; a13=y.shift(1).rolling(13).mean(); m=(.5*swing(F[k])+a13-y)[V].abs(); print(f"  {k:8} ships miss {m.mean():.0f}, 13-week average {(a13-y)[V].abs().mean():.0f}, goes together {np.corrcoef(swing(F[k])[V],(y-a13)[V])[0,1]:+.2f}")
