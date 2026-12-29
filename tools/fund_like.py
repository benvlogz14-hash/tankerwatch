import pandas as pd,numpy as np
def g(k):
    d=pd.read_excel(k+".xls",sheet_name="Data 1",header=None); print(d.iloc[2,1]); d=d.iloc[3:,:2].dropna(); return pd.Series(d[1].astype(float).values,pd.to_datetime(d[0]).dt.normalize())
a,b=g("RCLC1"),g("RCLC2"); f=pd.DataFrame({"c1":a,"c2":b}).dropna(); print(f.index[0],f.index[-1],len(f)); print(f["2020-04-16":"2020-04-24"]); print(f.tail(2))
# last trading day: 3 business days before the 25th of the month before delivery (or before the last business day ahead of it)
# counted on the exchange's own calendar, so a day without a price does not move it (found by Donald)
import pandas.tseries.holiday as H
class Exchange(H.AbstractHolidayCalendar):
    rules=[H.Holiday("new year",month=1,day=1,observance=H.sunday_to_monday),H.USMartinLutherKingJr,H.USPresidentsDay,H.GoodFriday,H.USMemorialDay,H.Holiday("4 july",month=7,day=4,observance=H.nearest_workday),
        H.USLaborDay,H.USThanksgivingDay,H.Holiday("christmas",month=12,day=25,observance=H.nearest_workday),H.Holiday("juneteenth",month=6,day=19,start_date="2022-01-01",observance=H.nearest_workday)]
days=f.index; real=pd.bdate_range(days[0],days[-1]+pd.Timedelta(days=40)).difference(Exchange().holidays(days[0],days[-1]+pd.Timedelta(days=60))); after=np.zeros(len(days),bool)
for m in pd.period_range(days[0],days[-1],freq="M"):
    d25=pd.Timestamp(m.year,m.month,25); e=real[real<=d25][-1]; before=real[real<e]
    if len(before)>=3 and (i:=days.searchsorted(before[-3],side="right"))<len(days): after[i]=True
prev=f.shift()
r=np.where(after,f.c1/prev.c2,f.c2/prev.c2); r[0]=1
idx=pd.Series(np.cumprod(r)*f.c1.iloc[0],days)
print("roll days",after.sum(),"min/max daily",r.min(),r.max())
print("check: fund-like yearly",idx.groupby(days.year).last().pct_change().round(3).to_dict())
idx.rename("Price").rename_axis("Date").to_csv("results/blind/wti-fund-like.csv")
