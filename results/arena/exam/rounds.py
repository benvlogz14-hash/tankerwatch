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
rng=np.random.default_rng(11); pool={n:[] for n in R}; out={}
sh=lambda v:float(v.mean()/(v.std()+1e-12)*252**.5)
print(f"{'round':16}{'rule':24}wins hold  $10->   hold  steady hold  fall  luck")
for m,(d,a) in M.items():
    d=d.reset_index(drop=True); p=d.price.to_numpy(float); ret=np.append(0,p[1:]/p[:-1]-1); k=(len(d)-a)//100; b=len(d)-100*k; h=daily(np.ones(len(d)),ret)[b:]
    for n,r in R.items():
        if '2024' in m and n in ('trend_switch_cost_calm','tight_two_of3 (mine)'): continue      # need the switch cost, which has no data after April 2024
        z=wishes(r,d); v=daily(z,ret)[b:]; mine=z[b-2:]; lk=[]
        for s in rng.integers(20,len(mine)-20,400):
            y=z.copy(); y[b-2:]=np.roll(mine,s); lk.append(sh(daily(y,ret)[b:]))
        per,ph=(np.prod(1+q.reshape(100,k),1)-1 for q in (v,h)); q=np.cumprod(1+v); pool[n].append((sh(v),lk)); e=dict(wins=int((per>0).sum()),hold=int((ph>0).sum()),ten=10*q[-1],ten_hold=10*np.prod(1+h),luck=float(np.mean(sh(v)>np.array(lk)))); out[m+':'+n]=e
        print(f"{m:16}{n:24}{e['wins']:4}{e['hold']:5}{e['ten']:8.2f}{e['ten_hold']:7.2f}{sh(v):7.2f}{sh(h):6.2f}{(1-q/np.maximum.accumulate(np.append(1,q))[1:]).max():6.0%}{e['luck']:6.0%}  {k}d")
print('\nALL NEW ROUNDS TOGETHER (bar: 95%)')
for n,x in pool.items():
    a=np.mean([i[0] for i in x]); l=np.mean([i[1] for i in x],0); out['together:'+n]=float((a>l).mean()); t=[e for k_,e in out.items() if k_.endswith(':'+n) and not k_.startswith('together')]; print(f"{n:24} luck {np.mean(a>l):.0%}  tests in profit {sum(e['wins'] for e in t)} of {100*len(t)}, holding {sum(e['hold'] for e in t)}")
json.dump(out,open(S+'vault/rounds.json','w'),default=float)
