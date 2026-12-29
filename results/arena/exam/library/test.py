"""Textbook rules with their published settings, on real USO and BNO prices. Nothing tuned. python test.py long.json
Traded one day late, 0.15 % per dollar traded, 0 to 100 % in the fund, cash earns nothing. Luck = share of 500 copies trading on the wrong days (shifted) that it beats."""
import sys,json,numpy as np,pandas as pd
D=json.load(open(sys.argv[1])); P={k:pd.Series(v['close'],pd.to_datetime(v['date'])) for k,v in D.items()}; C=.0015
month=lambda s:s.where(pd.Series(s.index.to_period('M'),s.index)!=pd.Series(s.index.to_period('M'),s.index).shift(-1)).ffill().fillna(0)     # decide at month end
def channel(p,a,b):
    hi=p.rolling(a).max().shift(1); lo=p.rolling(b).min().shift(1); return pd.Series(np.where(p>hi,1.,np.where(p<lo,0.,np.nan)),p.index).ffill().fillna(0)
def rsi(p,n=14):
    d=p.diff(); u=d.clip(lower=0).ewm(alpha=1/n).mean(); v=-d.clip(upper=0).ewm(alpha=1/n).mean(); r=100-100/(1+u/v); return pd.Series(np.where(r<30,1.,np.where(r>70,0.,np.nan)),p.index).ffill().fillna(0)
def calm(p,n=21,power=2):
    r=p.pct_change(); v=r.rolling(n).std(); return ((r.expanding(252).std()/v)**power).clip(0,1).fillna(0)
f=lambda x:x.astype(float)
R={'just holding':lambda p:p*0+1.,
 'trend: up over 12 months (monthly)':lambda p:month(f(p>p.shift(252))),
 'trend: average of 1, 3, 12 months (monthly)':lambda p:month((f(p>p.shift(21))+f(p>p.shift(63))+f(p>p.shift(252)))/3),
 'trend: above 10-month average (monthly)':lambda p:month(f(p>p.rolling(210).mean())),
 'trend: 50-day over 200-day average':lambda p:f(p.rolling(50).mean()>p.rolling(200).mean()),
 'trend: new 55-day high, out at 20-day low':lambda p:channel(p,55,20),
 'risk: less when swings are big (variance)':lambda p:calm(p),
 'risk + trend: both':lambda p:calm(p)*month(f(p>p.shift(252))),
 'bounce: buy after a down week, hold a week':lambda p:f(p.pct_change(5)<0).where(p.index.dayofweek==4).ffill(limit=6).fillna(0),
 'bounce: RSI under 30, out over 70':rsi,
 'season: own oil February to September':lambda p:pd.Series(np.isin((p.index+pd.Timedelta(days=2)).month,range(2,10)).astype(float),p.index),
 'oil shares lead: energy shares up over a month':lambda p:f(P['XLE'].pct_change(21).reindex(p.index).ffill()>0)}
def run(w,r):
    l=np.zeros_like(w); l[2:]=w[:-2]; pv=np.zeros_like(l); pv[1:]=l[:-1]; return l*r-np.abs(l-pv)*C
def stats(x,on):
    e=np.cumprod(1+x); c=np.concatenate([[0],np.cumsum(np.log1p(x))]); g=lambda k:np.mean([(c[i+k]-c[i])>0 for i in range(0,len(x)-k+1,5) if on[i:i+k].any()] or [0]); return e[-1],1-(e/np.maximum.accumulate(e)).min(),x.mean()/x.std()*252**.5 if x.std() else 0,g(21),g(252)
if __name__=='__main__':
    rng=np.random.default_rng(3)
    for s,a,b in (('USO','2007-06-01','2016-01-01'),('USO','2016-01-01','2027-01-01'),('BNO','2011-08-01','2027-01-01')):
        p=P[s]; r=p.pct_change().fillna(0).to_numpy(); k=np.asarray((p.index>=a)&(p.index<b)); print(f"\n{s} {a[:4]} to {min(str(p.index[-1])[:4],b[:4])}\n{'rule':48}{'$1,000 is':>10}{'worst':>7}{'steady':>8}{'months+':>8}{'years+':>8}{'in oil':>7}{'beats luck':>11}")
        for n,fn in R.items():
            w=fn(p).to_numpy(float); x=run(w,r)[k]; e,dd,sh,m,y=stats(x,np.roll(w,2)[k]>0); wk=w[k]; rk=r[k]; T=len(wk); l=[np.prod(1+run(np.roll(wk,int(q)),rk)) for q in rng.integers(60,T-60,500)]
            print(f"{n:48}{1000*e:10,.0f}{dd:7.0%}{sh:8.2f}{m:8.0%}{y:8.0%}{wk.mean():7.0%}{(np.array(l)<e).mean() if n!='just holding' else float('nan'):11.0%}")
