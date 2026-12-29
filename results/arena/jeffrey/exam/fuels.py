import pandas as pd,numpy as np
def g(k):
    d=pd.read_excel(k+".xls",sheet_name="Data 1",header=None); print(d.iloc[2,1]); d=d.iloc[3:,:2].dropna(); return pd.Series(d[1].astype(float).values,pd.to_datetime(d[0]).dt.normalize())
for n,a,b,back in (("heating","EER_EPD2F_PE1_Y35NY_DPG","EER_EPD2F_PE2_Y35NY_DPG",1),("gasoline","EER_EPMRR_PE1_Y35NY_DPG","EER_EPMRR_PE2_Y35NY_DPG",1),("natgas","RNGC1","RNGC2",3)):
    f=pd.DataFrame({"a":g(a),"b":g(b)}).dropna(); f=f[(f>0).all(axis=1)]; days=f.index; ex=pd.Series(days,days).groupby([days.year,days.month]).nth(-back); p=f.shift(); after=pd.Series(days,days).shift().isin(ex.values).to_numpy()
    e=(np.log(f.a/p.b)).abs(); s=(np.log(f.a/p.a)).abs(); sh={k:float((e-s)[pd.Series(after,days).shift(k,fill_value=False)].median().round(4)) for k in (-2,-1,0,1,2)}
    r=np.where(after,f.a/p.b,f.b/p.b); r[0]=1; o=pd.DataFrame({"price":100*np.cumprod(r),"gap":(f.b/f.a-1).clip(-.3,.3)},days).rename_axis("Date"); o.to_csv(f"../vault/{n}.csv")
    print("  ",n,days[0].date(),days[-1].date(),len(f),"rolls",after.sum(),"longest hole",days.to_series().diff().dt.days.max(),"roll-day check (lowest at 0 is right)",sh)
