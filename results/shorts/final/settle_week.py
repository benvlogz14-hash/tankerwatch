NAME="settle_week"; WHY="fear-futures premium runs off into the monthly settlement; funds must keep rolling"; HOLD=5
"""FROZEN. Short VIXY for the last 5 trading days up to the monthly VIX settlement, only while VIX is below VIX3M. Same signal as one part of three_legs.py, so a pass here is no second proof."""
import numpy as np, pandas as pd
from pandas.tseries.holiday import AbstractHolidayCalendar,Holiday,sunday_to_monday,nearest_workday,USMartinLutherKingJr,USPresidentsDay,GoodFriday,USMemorialDay,USLaborDay,USThanksgivingDay
FUND="VIXY"; SIDE=-1; ONE=True; CUT=2.5; LO=.95; DAY=4; LOOK=5; TANKERS=("FRO","DHT","TNK","STNG","INSW")
class NYSE(AbstractHolidayCalendar):
    rules=[Holiday("ny",month=1,day=1,observance=sunday_to_monday),USMartinLutherKingJr,USPresidentsDay,GoodFriday,USMemorialDay,Holiday("j",month=6,day=19,start_date="2022-01-01",observance=nearest_workday),Holiday("i",month=7,day=4,observance=nearest_workday),USLaborDay,USThanksgivingDay,Holiday("x",month=12,day=25,observance=nearest_workday)]
H=NYSE().holidays("2003-01-01","2031-12-31"); D=pd.bdate_range("2003-01-01","2031-12-31").difference(H)
def settlements():
    out=[]
    for f in pd.date_range(D[0]+pd.Timedelta(days=40),"2031-11-30"):
        if f.weekday()==4 and 15<=f.day<=21:
            x=f-pd.Timedelta(days=1) if f in H else f
            out.append(D[D.searchsorted(x-pd.Timedelta(days=30),side="right")-1])
    return pd.DatetimeIndex(out)
_a=D.searchsorted(settlements()); _i=np.arange(len(D))
TO=pd.Series(_a[np.minimum(np.searchsorted(_a,_i),len(_a)-1)]-_i,D)     # trading days until settlement, 0 = that day
def signal(P):
    I=P["SPY"].index; R=P["_VIX"].close.reindex(I).ffill()/P["_VIX3M"].close.reindex(I).ffill(); before=(TO==4).shift(-1,fill_value=False).astype(float).reindex(I).fillna(0)>0
    return pd.DataFrame({"VIXY":-(before&(R<1)).astype(float)},index=I)
