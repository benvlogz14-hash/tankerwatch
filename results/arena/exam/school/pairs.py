"""Pairs: when two fuels that move together drift apart, buy the one that fell behind. Futures prices only, one day late, 0.15 % per dollar traded per leg.
Fixed before running: z = distance of the log price ratio from its 60-day average, in 60-day spreads. Enter beyond 1.5, leave at 0. Main setting (60, 1.5); the others show if it hangs on it."""
import sys; sys.path.insert(0,'.')
import pandas as pd,numpy as np
from itertools import combinations
D={'crude':pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0).Price}
for m in ('heating','gasoline','natgas'): D[m]=pd.read_csv(f'results/arena/exam/school/{m}.csv',parse_dates=['Date'],index_col=0).price
P=pd.DataFrame(D); sh=lambda v:v.mean()/(v.std()+1e-12)*252**.5; N=0
def pos(a,b,n,k):
    x=np.log(a/b); z=((x-x.rolling(n).mean())/x.rolling(n).std()).to_numpy(); s=np.zeros(len(z)); c=0
    for i,v in enumerate(z):
        if c==0: c=-1 if v>k else 1 if v<-k else 0
        elif c*v>=0: c=0
        s[i]=c
    return s                       # +1: a fell behind, buy a
def net(w,r,c=.0015): w=np.append(0,w); l=w[:-1]; return pd.Series(np.append(0,l[:-1])*r.to_numpy()-np.abs(np.diff(np.append(0,np.append(0,l[:-1]))))*c,r.index)
def show(name,v,base,n=21):
    global N; k=len(v)//n; f=lambda x:(np.prod(1+x.to_numpy()[-k*n:].reshape(k,n),1)>1); N+=k; on=np.abs(v.to_numpy()[-k*n:]).reshape(k,n).sum(1)>0; w=f(v)
    print(f"{name:44}{k:4} months, won {w.mean():4.0%} (of active {w[on].mean():4.0%}), hold {f(base).mean():4.0%} | steady {sh(v):5.2f} hold {sh(base):5.2f} | $10 -> {10*np.prod(1+v):7.2f}, worst fall {(1-(1+v).cumprod()/(1+v).cumprod().cummax()).max():4.0%}")
for a,b in combinations(P,2):
    Q=P[[a,b]].dropna(); r=Q.pct_change().fillna(0); half=(r[a]+r[b])/2
    for lab,s in (('to 2014',slice(None,'2014')),('2015 on',slice('2015',None))):
        p=pos(Q[a],Q[b],60,1.5); both=.5*(net(p,r[a])+net(-p,r[b])); only=net(np.where(p>0,1,np.where(p<0,0,.5)),r[a])+net(np.where(p<0,1,np.where(p>0,0,.5)),r[b])
        show(f"{a}/{b} {lab}: buy one, short other",both[s],half[s]); show(f"{a}/{b} {lab}: buy the laggard only",only[s],half[s])
print('\nother settings, crude/heating, steadiness of buy one, short other (all years)'); Q=P[['crude','heating']].dropna(); r=Q.pct_change().fillna(0)
print({(n,k):round(float(sh(.5*(net(pos(Q.crude,Q.heating,n,k),r.crude)+net(-pos(Q.crude,Q.heating,n,k),r.heating)))),2) for n in (20,60,120,250) for k in (1,1.5,2)}); print('monthly tests',N)
