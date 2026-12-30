"""Round 4's best real pupil lives on the CFTC position facts. Is that luck? The same rule with only those facts slid to other days, 100 times. It was picked for doing well in practice (1997-2015), so 2016-2026 is the fair column.
python bets_luck.py PST outside.json FRESH real2.json"""
import school as s,endless as e,sys,json,numpy as np,pandas as pd
sc=s.make(sys.argv[1],sys.argv[2],sys.argv[3],0); g=json.load(open(sys.argv[4]))['best'][0][1]; n0=len(sc.meta)-sc.new; own=[i for i,m in enumerate(sc.meta) if m[0]=='+bets']; print(g)
real={k:v.copy() for k,v in sc.f.items() if k in sc.M}; P=(('1997-2015',1997,2015),('2016-2026',2016,2026),('2016-2026, 2020 set equal to holding',2016,2026)); rng=np.random.default_rng(7)
def run():
    o=sc.lesson(g,2026)[0]; d=pd.concat([v[0].me-v[0].hold for v in o.values()],axis=1).mean(axis=1)['2016':]; y=d.groupby(d.index.year).sum(); n={k:(v[0].assign(me=v[0].me.where(v[0].index.year!=2020,v[0].hold)),v[1]) for k,v in o.items()}; return [e.marks(n if '2020 set' in t else o,a,b) for t,a,b in P],y
m,y=run(); R=[]
def lucky(i):
    for k in real:
        a=real[k].copy(); on=np.flatnonzero(a[:,own].any(1)); a[np.ix_(on,own)]=np.roll(a[np.ix_(on,own)],int((.05+.9*i/99)*len(on)),0); sc.f[k]=a          # slid inside the years that have the data
    return run()[0]
from multiprocessing import get_context
with get_context('fork').Pool(4) as pool: R=pool.map(lucky,range(100))
for j,(n,_,_) in enumerate(P):
    print(f"{n}: ${m[j]['money']:,.0f} (hold {m[j]['hold']:,.0f}), steady {m[j]['steady']:.2f} (hold {m[j]['hold_steady']:.2f}), fall {m[j]['fall']:.0%} | wrong days: middle ${np.median([r[j]['money'] for r in R]):,.0f}, steady {np.median([r[j]['steady'] for r in R]):.2f} | real beats {np.mean([r[j]['money']<m[j]['money'] for r in R]):.0%} in money, {np.mean([r[j]['steady']<m[j]['steady'] for r in R]):.0%} in steadiness")
print('gain on holding per year:',' '.join(f'{a}:{np.expm1(b):+.0%}' for a,b in y.items()))
h=pd.concat([pd.Series(np.log1p(sc.r[k]),sc.M[k].index) for k in sc.M],axis=1)['2016':]; h=np.log(np.exp(h).mean(axis=1)).cumsum(); print(f'holding, worst fall 2016-2026: {1-np.exp((h-h.cummax()).min()):.0%}')
