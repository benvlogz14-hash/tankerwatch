import sys; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from tankerwatch.research.arena import *
from tankerwatch.research.evolve import signals
from tankerwatch.research import stocks as K
S='/tmp/claude-0/s/474386326014/scratchpad/'; w=K.features(pd.read_csv('results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0).sort_index()); M={}
o=pd.read_csv(S+'vault/all.csv',index_col=0); o.index=pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date']).Date; M['crude']=o
for m in ('heating','gasoline','natgas'): x=pd.read_csv(S+f'vault/{m}.csv',parse_dates=['Date'],index_col=0); M[m]=x.join(K.on_days(w,x.index))
for m in 'ABCD': M[m]=pd.read_csv(f'results/arena/school/{m}.csv',index_col=0)
r=load_rule(S+'don2/calm_down_days.py'); T=0
print('1. SAME RULE, LONGER TESTS: share in profit, rule / holding, 8 markets'); V={}
for m,d in M.items():
    p=d.price.to_numpy(float); ret=np.append(0,p[1:]/p[:-1]-1); V[m]=(daily(wishes(r,d.reset_index(drop=True)),ret)[1000:],ret[1000:])
for n,l in ((5,'1 week'),(21,'1 month'),(63,'3 months'),(126,'6 months'),(252,'1 year')):
    a,b=[np.concatenate([np.add.reduceat(np.log1p(np.maximum(v[i][:len(v[i])//n*n],-.99)),np.arange(0,len(v[i])//n*n,n)) for m,v in V.items() if m!='natgas'])>0 for i in (0,1)]; T+=len(a); print(f"   {l:9}{a.mean():5.0%} /{b.mean():5.0%}  ({len(a)} tests)")
print('2. EVERY SIGNAL, one-month tests: chosen on the first half of each market, checked on the second'); A,B=[],[]; names=None
for m,d in M.items():
    if m in('natgas',): continue
    X,nm=signals(d.reset_index(drop=True)); p=d.price.to_numpy(float); f=np.full(len(p),np.nan); f[:-23]=p[23:]/p[2:-21]-1; k=np.arange(600,len(p)-23,21); h=len(k)//2; names=nm if names is None else [q for q in names if q in nm]
    for K_,L in ((k[:h],A),(k[h:],B)): L.append(pd.DataFrame({'win':(X[K_]*(f[K_]>.003)[:,None]).sum(0),'n':X[K_].sum(0),'sum':(X[K_]*f[K_][:,None]).sum(0)},index=nm)); T+=int(X[K_].sum())
a,b=(sum(x.loc[names] for x in L) for L in (A,B)); a,b=a[a.n>150],b.loc[a.index[a.n>150]]; wa,wb=a.win/a.n,b.win/b.n; base=lambda L:sum(x.win.sum() for x in L)/sum(x.n.sum() for x in L)
print(f"   signals {len(a)}, any month at all: first half {base(A):.0%}, second half {base(B):.0%}; above 60% in first half: {(wa>.6).sum()}, still above 60% later: {((wa>.6)&(wb>.6)).sum()}; first-to-second link {wa.corr(wb):.2f}")
for s in wa.sort_values(ascending=False).index[:8]: print(f"   {s:36} first {wa[s]:.0%}  later {wb[s]:.0%}  average month later {b['sum'][s]/b.n[s]:+.1%} on {int(b.n[s])}")
print('tests',T)
