NAME="final_three_legs"; HOLD=5
WHY="fear funds bleed once panic passes and before futures settle; chased tanker shares fade (one tanker at a time); fixed-weight funds must rebalance into the month's loser before month end"
"""FROZEN, self-contained. Joins r2_basket_final_vixy.py and r2_month_rebalance_final.py, settings unchanged. Fear leg: act at the next open if (a) VIX/VIX3M was above 1 within 20 days and is now below 0.95, or
(b) the next day is 4 trading days before VIX settlement and VIX/VIX3M is below 1. Tanker leg: 5-day jump above 2.5 usual moves is sold
short. Settlement = 30 days before the next month's third Friday (Thursday if that Friday is a holiday), known years ahead."""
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
def fear_tank(P):
    I=P["SPY"].index; R=P["_VIX"].close.reindex(I).ffill()/P["_VIX3M"].close.reindex(I).ffill()
    before=(TO==DAY).shift(-1,fill_value=False).astype(float).reindex(I).fillna(0)>0
    o={FUND:SIDE*(((R.rolling(20).max()>1)&(R<LO))|(before&(R<1))).astype(float)}
    Z=pd.DataFrame({t:(c.pct_change(LOOK)/(c.pct_change().rolling(60).std().shift(LOOK)*LOOK**.5)).reindex(I) for t in TANKERS if t in P for c in [P[t].close]},index=I)
    S=Z>CUT
    if ONE:                                                             # strongest jump only; nothing new until it is bought back
        z=Z.where(S).fillna(-9).to_numpy(); s=np.zeros(z.shape,bool); i=0
        while i<len(z):
            j=z[i].argmax() if z.shape[1] else 0
            if z.shape[1] and z[i,j]>0: s[i,j]=True; i+=HOLD
            else: i+=1
        S=pd.DataFrame(s,index=I,columns=Z.columns)
    for t in Z: o[t]=-S[t].astype(float)
    return pd.DataFrame(o,index=I).fillna(0)

_g=pd.Series(1,D).groupby(D.to_period("M")); LEFT=_g.transform("size")-_g.cumsum()      # trading days still to come this month
def month_end(P):
    I=P["SPY"].index; S=["SPY","QQQ","IWM"]; s=pd.DataFrame(0.,I,S+["TLT"]); c=pd.DataFrame({t:P[t].close for t in ("SPY","TLT")}).dropna()
    m=c.index.to_period("M"); r=c/c.groupby(m).last().shift(1).reindex(m).set_index(c.index)-1
    x=(r.SPY-r.TLT)[LEFT.reindex(c.index)==5].dropna(); z=x/x.rolling(36).std().shift(1)
    s.loc[z.index[z>.5],"TLT"]=1.; s.loc[z.index[z<-.5],S]=1.
    return s
def signal(P): return pd.concat([fear_tank(P),month_end(P)],axis=1).fillna(0)
