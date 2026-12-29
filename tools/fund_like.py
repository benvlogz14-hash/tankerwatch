import pandas as pd,numpy as np
def g(k):
    d=pd.read_excel(k+".xls",sheet_name="Data 1",header=None); print(d.iloc[2,1]); d=d.iloc[3:,:2].dropna(); return pd.Series(d[1].astype(float).values,pd.to_datetime(d[0]).dt.normalize())
a,b=g("RCLC1"),g("RCLC2"); f=pd.DataFrame({"c1":a,"c2":b}).dropna(); print(f.index[0],f.index[-1],len(f)); print(f["2020-04-16":"2020-04-24"]); print(f.tail(2))
# last trading day: 3 business days before the 25th of the month before delivery (or before the last business day ahead of it)
days=f.index; exp=set()
for m in pd.period_range(days[0],days[-1],freq="M"):
    d25=pd.Timestamp(m.year,m.month,25); before=days[days<(d25 if d25 in days else days[days<d25][-1] if len(days[days<d25]) else d25)]
    if len(before)>=3: exp.add(before[-3])
prev=f.shift(); after=pd.Series(days,days).shift().isin(exp)
r=np.where(after,f.c1/prev.c2,f.c2/prev.c2); r[0]=1
idx=pd.Series(np.cumprod(r)*f.c1.iloc[0],days)
print("roll days",after.sum(),"min/max daily",r.min(),r.max())
print("check: fund-like yearly",idx.groupby(days.year).last().pct_change().round(3).to_dict())
idx.rename("Price").rename_axis("Date").to_csv("results/blind/wti-fund-like.csv")
