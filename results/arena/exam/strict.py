import sys,json; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from tankerwatch.research.arena import *
from tankerwatch.research import stocks as K
S='/tmp/claude-0/s/474386326014/scratchpad/'; w=K.features(pd.read_csv('results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0).sort_index())
R={n:load_rule(S+f'don2/results/arena/donald/round2/{n}.py') for n in ('calm_down_days','news_reaction_slow','trend_switch_cost_calm')}; R['tight_two_of3 (mine)']=load_rule(S+'arena2/rules/tight_two_of3.py')
M={}
for m in ('heating','gasoline','natgas'):
    x=pd.read_csv(S+f'vault/{m}.csv',parse_dates=['Date'],index_col=0); M[m]=(x.join(K.on_days(w,x.index)),1000)
c=pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0).Price; end=c.index[-1]
for m,f in (('US oil 2024-26','wti-daily'),('Brent 2024-26','brent-daily')):
    p=pd.read_csv(f'results/blind/{f}.csv',parse_dates=['Date'],index_col=0).Price; p=p[p>0]
    if 'US' in m: q=p[end:]; p=pd.concat([c,q.iloc[1:]/q.iloc[0]*c.iloc[-1]])
    x=pd.DataFrame({'price':p/p.iloc[0]*100,'gap':np.nan}); M[m]=(x.join(K.on_days(w,x.index)),int((x.index<=end).sum()))
# luck copies slide ALL markets by the same number of days, so shared ups and downs stay shared
rng=np.random.default_rng(12); sh=lambda v:float(v.mean()/(v.std()+1e-12)*252**.5); old={}
g=M['gasoline'][0].index[1000]; out={}
for n in ('calm_down_days','news_reaction_slow'):
    Z,Q={},{}
    for m,(d,a) in M.items():
        p=d.price.to_numpy(float); Q[m]=pd.Series(np.append(0,p[1:]/p[:-1]-1),d.index).iloc[a:]; Z[m]=pd.Series(wishes(R[n],d.reset_index(drop=True)),d.index).iloc[a:]
    blocks=[(['heating','natgas'],None,g),(['heating','natgas','gasoline'],g,None),(['US oil 2024-26','Brent 2024-26'],None,None)]
    T=[]
    for ms,a,b in blocks:
        z=pd.concat({m:Z[m][a:b] for m in ms},axis=1).ffill().dropna(); q=pd.concat({m:Q[m] for m in ms},axis=1).reindex(z.index).fillna(0); T.append((ms,z.to_numpy(),q.to_numpy()))
    def total(shift):
        parts={}
        for (ms,z,q),s in zip(T,shift):
            y=np.roll(z,s,0)
            for i,m in enumerate(ms): parts.setdefault(m,[]).append(daily(y[:,i],q[:,i]))
        v={m:np.concatenate(x) for m,x in parts.items()}; return np.mean([sh(x) for x in v.values()]), np.mean([sh(x) for m,x in v.items() if m!='natgas'])
    me=total([0]*3); lk=np.array([total([rng.integers(20,len(t[1])-20) for t in T]) for _ in range(1000)]); out[n]=[float((me[i]>lk[:,i]).mean()) for i in (0,1)]
    hold=np.mean([sh(np.concatenate([q[:,ms.index(m)] for ms,z,q in T if m in ms])) for m in M]); print(f"{n:22} strict luck {out[n][0]:.1%}, without natural gas {out[n][1]:.1%}; steadiness {me[0]:.2f}, holding {hold:.2f}")
json.dump(out,open(S+'vault/strict.json','w'))
