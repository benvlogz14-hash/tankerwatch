"""Check of Jeffrey's diary: how much of the week-ahead call's lead is left without the three crashes, and is that also so for the 44 slightly changed versions? python quiet.py PYSYSTEMTRADE_DIR   (1997 to 2023, without the Yahoo file)"""
import sys,os; H=os.path.dirname(os.path.abspath(__file__)); src=open(H+'/shake.py').read().split("base=go()")[0]; src=src.replace("return f('1997','2023'),f('1997','2010'),f('2011','2023')","return score(K)")
import numpy as np,pandas as pd
CR=[('2008-07','2009-06'),('2014-10','2016-06'),('2020-01','2020-12')]
def score(K):
    x=pd.concat(list(K.values()),axis=1).sort_index().fillna(0)['1997':'2023'].mean(axis=1); q=x.copy()
    for a,b in CR: q[a:b]=0
    return 1000*np.exp(x.sum()),1000*np.exp(q.sum()),1000*np.exp(q['2011':].sum())
G={'__file__':H+'/shake.py','__name__':'x','score':score}; exec(src,G); go,P,STEPS=G['go'],G['P'],G['STEPS']
R={k:p.pct_change().fillna(0) for k,p in P.items()}; h=score({k:np.log1p(r) for k,r in R.items()}); a=score({k:np.log1p(w*R[k])-.0015*w.diff().abs().fillna(0) for k,p in P.items() for w in [(p>p.rolling(100).mean()).astype(float).shift(2).fillna(0)]})
show=lambda n,v:print(f'{n:24} all years ${v[0]:7,.0f} | without the crashes ${v[1]:7,.0f} | the same, 2011-2023 ${v[2]:6,.0f}',flush=True)
show('holding',h); show('100-day average',a); show('call, as in the app',go()); rng=np.random.default_rng(8); A=[]
A+=[go(tuple(z for z in STEPS if z!=q)) for q in STEPS]+[go(drop=lambda n,w=w:w in n) for w in ('move','gap','place','wildness')]+[go(drop=lambda n,w=w:n.endswith(f' {w:g}')) for w in (-1.5,-1,-.5,0,.5,1,1.5)]+[go(vol=v) for v in (40,50,80,100)]
A+=[go(tuple(sorted({1,2,3}|{int(round(z*rng.uniform(.85,1.15))) for z in STEPS[3:]}))) for _ in range(20)]
A=np.array(A); show(f'{len(A)} small changes, middle',np.median(A,0)); print('share that beats holding: all years, without the crashes, the same 2011-2023:',[f'{np.mean(A[:,i]>h[i]):.0%}' for i in range(3)],'| lowest and highest without the crashes',A[:,1].min().round(),A[:,1].max().round())
