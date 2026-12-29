"""Rehearsal: start the Race on every past day and see what 2 weeks, 3 months and longer can tell. python results/arena/exam/rehearsal.py
USO = fund-like US oil, BNO = physical Brent (no switch cost, so a bit kind). 2007 to April 2024."""
import sys; sys.path.insert(0,'.')
import numpy as np,pandas as pd
from tankerwatch.trading import race as R
u=pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0).Price; b=pd.read_csv('results/blind/brent-daily.csv',parse_dates=['Date'],index_col=0).Price; P=pd.DataFrame({'USO':u,'BNO':b}).dropna(); P=P[(P>0).all(axis=1)]
ret=P.pct_change().fillna(0); W={k:{f:r[2](P[f]).to_numpy(float) for f in R.FUNDS} for k,r in R.RULES.items()}; a=int((P.index<'2007-01-01').sum()); n=len(P); T=0
lr={k:np.log1p(np.mean([R.growth(W[k][f],ret[f].to_numpy()) for f in R.FUNDS],0)) for k in W}
def copies(k):
    return np.log1p(np.mean([R.growth(np.column_stack([np.concatenate([np.full(s,W[k][f][0]),W[k][f][:-s]]) for s in R.SHIFTS]),ret[f].to_numpy()) for f in R.FUNDS],0))
cs=lambda x:np.concatenate([np.zeros((1,*x.shape[1:])),np.cumsum(x,0)]); C={k:cs(lr[k]) for k in lr}; X={k:cs(copies(k)) for k in ('calm_down','calm_market')}
print('rule         length     ahead of holding   made money (holding)   passes the bar   a lucky copy would pass')
for k in X:
    for m,t in ((10,'2 weeks'),(63,'3 months'),(126,'6 months'),(252,'1 year')):
        s=np.arange(a,n-m); me=C[k][s+m]-C[k][s]; h=C['hold'][s+m]-C['hold'][s]; c=X[k][s+m]-X[k][s]; T+=len(s)*102
        beat=(me[:,None]>c).sum(1); rank=c.argsort(1).argsort(1); print(f"{k:12} {t:9} {np.mean(me>h):10.0%} {np.mean(me>0):18.0%} ({np.mean(h>0):.0%}) {np.mean((me>h)&(beat>=95)):18.1%} {np.mean((c>h[:,None])&(rank>=95)):18.1%}")
print('simulated races',f'{T:,}')
