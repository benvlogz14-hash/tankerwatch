"""Two more textbook ideas. python carry_short.py long.json
1. Own oil only when the next futures month is cheaper than this one (you gain when switching). Crude futures file, to April 2024.
2. Shorting, as a study only (the founders' rules forbid it): 100 % short when the 55/20 trend rule is out. Borrow fee 3 % a year assumed."""
import sys; sys.argv=[sys.argv[0],sys.argv[1]]
from test import *
u=pd.read_csv('../../../blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0); q=u['Price']; r=q.pct_change().fillna(0).to_numpy(); gap=pd.read_csv('curve.csv',parse_dates=['Date'],index_col=0).gap.reindex(q.index).ffill(); up=f(q>q.shift(252))
print('1. Fund-like US oil: $1,000 becomes / worst fall / months won / years won / in oil / beats luck'); rng=np.random.default_rng(6)
for a,b in (('1986-06','2005'),('2005','2015'),('2015','2024-04-05')):
    print('  ',a,'to',b); k=np.asarray((q.index>=a)&(q.index<b))
    for n,w in {'just holding':q*0+1.,'curve pays you (daily)':f(gap<0),'curve pays you (month end)':month(f(gap<0)),'curve pays you and trend is up':month(f(gap<0)*up),'new 55-day high rule':channel(q,55,20)}.items():
        w=w.to_numpy(float); x=run(w,r)[k]; e,d,_,m,y=stats(x,np.roll(w,2)[k]>0); wk,rk=w[k],r[k]; l=np.mean([np.prod(1+run(np.roll(wk,int(z)),rk))<e for z in rng.integers(60,len(wk)-60,300)]) if n!='just holding' else np.nan
        print(f"     {n:34}{1000*e:9,.0f}{d:7.0%}{m:6.0%}{y:6.0%}{wk.mean():6.0%}{l:6.0%}")
print('2. Shorting when the trend rule is out: $1,000 becomes / worst fall')
for s in ('USO','BNO'):
    p=P[s]; r=p.pct_change().fillna(0).to_numpy(); w=channel(p,55,20).to_numpy(); k=np.asarray(p.index>='2011-08-01')
    for n,z in (('buy or stay out',w),('buy or short',2*w-1),('only short',w-1),('always short',w*0-1)):
        x=(run(z,r)-(np.roll(z,2)<0)*.03/252)[k]; e,d,_,m,y=stats(x,np.ones(k.sum(),bool)); print(f"   {s} {n:18}{1000*e:9,.0f}{d:7.0%}")
