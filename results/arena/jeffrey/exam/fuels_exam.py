import sys,json; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from tankerwatch.research.arena import *
from tankerwatch.research import stocks as K
S='/tmp/claude-0/s/474386326014/scratchpad/'; w=pd.read_csv('results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0).sort_index(); F=K.features(w); R={n:load_rule(S+f'arena2/rules/{n}.py') for n in ('tight_two_of3','steady_five_ramp_f10','fresh_twofloor')}; out={}; V={}
print(f"{'':32}profit hold 20%+  $10->   hold  steady hold fall inoil luck | $50 a test, holding")
for m in ('heating','gasoline','natgas'):
    x=pd.read_csv(S+f'vault/{m}.csv',parse_dates=['Date'],index_col=0); d=x.join(K.on_days(F,x.index)); p=x.price.to_numpy(); ret=np.append(0,p[1:]/p[:-1]-1); V[m,'holding']=pd.Series(ret,x.index)
    for n,r in R.items():
        e=exam(r,d.reset_index(drop=True),start=500); v=daily(wishes(r,d.reset_index(drop=True)),ret); V[m,n]=pd.Series(v,x.index); z=e['days_each']; f=lambda q:float(50*(np.prod(1+q[-100*z:].reshape(100,z),1)-1).sum()); e['fifty'],e['fifty_holding']=f(v),f(ret); out[m+':'+n]=e
        print(f"{m:9}{n:23}{e['in_profit']:4}{e['in_profit_holding']:6}{e['tests_20pct']:5}{e['ten_dollars']:8.2f}{e['ten_dollars_holding']:7.2f}{e['steadiness']:7.2f}{e['steadiness_holding']:6.2f}{e['worst_fall']:5.0%}{e['time_in_oil']:5.0%}{e['beats_luck']:5.0%} | {e['fifty']:6.0f} {e['fifty_holding']:6.0f}  {z}d")
o=pd.read_csv(S+'vault/all.csv',index_col=0); dt=pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date']).Date; p=o.price.to_numpy(); ret=np.append(0,p[1:]/p[:-1]-1); V['crude','holding']=pd.Series(ret,dt)
for n,r in R.items(): V['crude',n]=pd.Series(daily(wishes(r,o),ret),dt)
D=pd.DataFrame(V); D=D['2006-06':'2024-04-05'].dropna(); print('\nall four fuels, a quarter each, 2006-06 on: $10 ->, a year, steadiness, worst fall, months in profit, years in profit')
for n in ['holding',*R]:
    b=D.xs(n,axis=1,level=1).mean(axis=1); q=np.cumprod(1+b); mo=(1+b).groupby([b.index.year,b.index.month]).prod()-1; y=(1+b).groupby(b.index.year).prod()-1
    print(f"{n:22}{10*q.iloc[-1]:7.2f}{q.iloc[-1]**(252/len(b))-1:7.1%}{b.mean()/b.std()*252**.5:6.2f}{(1-q/q.cummax()).max():5.0%} {(mo>0).sum()}/{len(mo)} {(y>0).sum()}/{len(y)}")
json.dump(out,open(S+'vault/grade_fuels.json','w'))
