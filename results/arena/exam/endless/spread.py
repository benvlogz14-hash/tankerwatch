"""Winning more weeks by not owning only oil: equal parts of US oil (USO, with the 100-day rule and without), US stocks, long US bonds and gold, evened out monthly. Dividends of the stock index are left out.
The four were picked by hand today, so this is an idea, not an exam. python spread.py outside.json"""
import json,sys,numpy as np,pandas as pd
D=json.load(open(sys.argv[1])); p=pd.DataFrame({n:pd.Series(D[s]['close'],pd.to_datetime(D[s]['date'])) for n,s in (('oil','USO'),('stocks','^GSPC'),('bonds','TLT'),('gold','GC=F'))}).dropna(); r=p.pct_change().fillna(0); w=(p.oil>p.oil.rolling(100).mean()).astype(float).shift(2).fillna(0); r['oil 100-day']=w*r.oil-.0015*w.diff().abs().fillna(0)
def mix(c):
    x=r[c]; o=[]
    for _,g in x.groupby([x.index.year,x.index.month]): v=(1+g).cumprod().mean(axis=1); o.append(v/v.shift(1).fillna(1)-1)
    return pd.concat(o)
for n,s in (('only oil',r.oil),('oil with the 100-day rule',r['oil 100-day']),('only stocks',r.stocks),('all four',mix(['oil','stocks','bonds','gold'])),('all four, oil by rule',mix(['oil 100-day','stocks','bonds','gold']))):
    for a in ('2006','2017'):
        q=s[a:]; f=lambda k:(1+q).resample(k).prod()-1; e=(1+q).cumprod(); y=f('YE'); print(f"{n:26} since {a}: weeks up {(f('W')>0).mean():.0%}, months {(f('ME')>0).mean():.0%}, years {(y>0).mean():.0%}, $1,000 -> {1000*e.iloc[-1]:,.0f}, worst fall {1-(e/e.cummax()).min():.0%}, average week {1000*(f('W')).mean():+.2f}, steady {q.mean()/q.std()*252**.5:.2f}")
