"""Donald's check of the textbook rule new_high (buy a 55-day high, sell a 20-day low) and of the luck check around it.
From the repository root: python results/arena/exam/library/donald/break_new_high.py [long.json]
Without long.json: crude = fund-like US oil to April 2024, Brent = physical price (no switch cost, so a bit kind). The rule's settings are the published ones; nothing is tuned here."""
import sys,os,json,tempfile; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=['.',os.path.dirname(H)]
import numpy as np,pandas as pd
rd=lambda f,c:pd.read_csv(f,parse_dates=[0],index_col=0)[c]
real=len(sys.argv)>1; crude=rd('results/blind/wti-fund-like.csv','Price'); brent=rd('results/blind/brent-daily.csv','Price'); E={f:rd(f'results/arena/exam/school/{f}.csv','price') for f in ('heating','gasoline','natgas')}
if not real:
    t=tempfile.NamedTemporaryFile('w',suffix='.json',delete=False); both=pd.concat([crude,brent],axis=1,keys=['a','b']).dropna()
    json.dump({k:dict(date=[str(x.date()) for x in v.index],close=v.tolist()) for k,v in (('USO',both.a),('BNO',both.b),('XLE',both.a))},t); t.close(); sys.argv=[sys.argv[0],t.name]
import importlib.util; sp=importlib.util.spec_from_file_location('lib',os.path.join(os.path.dirname(H),'test.py')); L=importlib.util.module_from_spec(sp); sp.loader.exec_module(L)
from tankerwatch.trading import race as R
RULES={k:f for k,f in L.R.items() if k!='just holding' and (real or 'shares lead' not in k)}; NH='trend: new 55-day high, out at 20-day low'; rng=np.random.default_rng(9)
end=lambda w,r:float(np.prod(1+L.run(w,r))); lucky=lambda w,r,sh:np.array([end(np.roll(w,int(q)),r) for q in sh])
print('1. PEEKING. Change all prices after a day; do earlier wishes move?')
p=L.P['USO']; q=p.copy(); m=len(p)-700; m+=int(np.flatnonzero(p.index[m:].to_period('M')!=p.index[m-1:-1].to_period('M'))[0]); q.iloc[m:]*=np.exp(np.cumsum(rng.normal(0,.03,len(p)-m)))
bad=[k for k,f in RULES.items() if 'shares lead' not in k and not np.allclose(f(p).to_numpy(float)[:m-1],f(q).to_numpy(float)[:m-1])]; print('   rules that peek:',bad or 'none','| Race rule equals the library rule:',bool(np.array_equal(R.new_high(p).to_numpy(float),L.R[NH](p).to_numpy(float))))
print('2. YEARS AND FUELS IT WAS NOT PICKED ON. $1,000 becomes (worst fall) | holding | beats luck')
for n,s,a,b in (('crude 1986-1996',crude,'1986','1996'),('crude 1997-2006',crude,'1997','2006'),('crude 1986-2006',crude,'1986','2006'),('heating oil 1995-2006',E['heating'],'1995','2006'),('natural gas 1995-2006',E['natgas'],'1995','2006'),('gasoline 2007-2024',E['gasoline'],'2007','2024')):
    w=R.new_high(s)[a:b].to_numpy(float); r=s.pct_change().fillna(0)[a:b].to_numpy(); x,h=L.run(w,r),np.append(0,r[1:]); e=np.prod(1+x); l=lucky(w,r,rng.integers(60,len(w)-60,500)); print(f"   {n:24}{1000*e:8,.0f} ({L.stats(x,x!=0)[1]:.0%}) | {1000*np.prod(1+h):8,.0f} ({L.stats(h,h!=0)[1]:.0%}) | {np.mean(l<e):.0%}")
print('3. IS THE LUCK CHECK FAIR? Worthless markets (days in random order): how often does the rule reach 95 %? Should be about 5 %')
r=p.pct_change().dropna().to_numpy()[-3900:]; hit=[]
for _ in range(300):
    x=rng.permutation(r); w=R.new_high(pd.Series(100*np.cumprod(1+x))).to_numpy(float); hit.append(np.mean(lucky(w,x,rng.integers(60,len(x)-60,100))<end(w,x)))
hit=np.array(hit); print(f"   95 % or more: {np.mean(hit>=.95):.1%} | 94 % or more: {np.mean(hit>=.94):.1%}")
print(f"4. BEST OF {len(RULES)}. Both funds since August 2011, one shift for all rules and funds")
Q={f:L.P[f] for f in ('USO','BNO')}; W={k:{f:fn(Q[f])['2011-08':].to_numpy(float) for f in Q} for k,fn in RULES.items()}; ret={f:Q[f].pct_change().fillna(0)['2011-08':].to_numpy() for f in Q}; T=min(len(v) for v in ret.values())
tot=lambda k,s:sum(end(np.roll(W[k][f],s),ret[f]) for f in Q)/2; sh=rng.integers(60,T-60,600); M=np.array([[tot(k,int(s)) for k in W] for s in sh]); me=np.array([tot(k,0) for k in W]); own=(M<me).mean(0); rank=M.argsort(0).argsort(0)/len(M); best=rank.max(1)
for k,v,e in sorted(zip(W,own,me),key=lambda x:-x[1])[:4]: print(f"   {k:48} $1,000 -> {1000*e:6,.0f}, beats {v:.0%} of lucky copies")
i=list(W).index(NH); print(f"   the rule alone {own[i]:.0%}. When all {len(W)} are lucky copies, the best of them reaches {own[i]:.0%} in {np.mean(best>=own[i]):.0%} of the tries; so counting the choice it beats luck {np.mean(best<own[i]):.0%}")
print(f"   Jeffrey's 94 %: the best of {len(W)} lucky rules reaches that in {np.mean(best>=.94):.0%} of the tries")
print('5. THE RACE. Started on every past day from 2007, 63 days')
P=pd.DataFrame(Q).dropna(); g=P.pct_change().fillna(0); a=int((P.index<'2007-01-01').sum()) if not real else 760; cs=lambda x:np.concatenate([np.zeros((1,*x.shape[1:])),np.cumsum(np.log1p(x),0)])
hold=cs(g.mean(axis=1).to_numpy()); st=np.arange(max(a,300),len(P)-63); out={}
for k in ('calm_down','calm_market','new_high'):
    w={f:R.RULES[k][2](P[f]).to_numpy(float) for f in Q}; x=cs(np.mean([R.growth(w[f],g[f].to_numpy()) for f in Q],0)); c=cs(np.mean([R.growth(np.column_stack([np.concatenate([np.full(s,w[f][0]),w[f][:-s]]) for s in R.SHIFTS]),g[f].to_numpy()) for f in Q],0))
    mv,hv,cv=x[st+63]-x[st],hold[st+63]-hold[st],c[st+63]-c[st]; ok=(mv>hv)&((mv[:,None]>cv).sum(1)>=95); u=np.cumsum(np.append(0,np.mean([np.append([0,0],w[f][:-2]) for f in Q],0))); idle=(u[st+63]-u[st])==0; out[k]=ok
    rk=np.array([np.searchsorted(np.sort(v),v) for v in cv]); tie=(np.abs(mv[:,None]-cv)<1e-12).sum(1); print(f"   {k:12} passes {ok.mean():.1%} (a lucky copy {np.mean((cv>hv[:,None])&(rk>=95)):.1%}), ahead of holding {np.mean(mv>hv):.0%}; owned nothing all 63 days in {idle.mean():.0%} of races, {np.sum(ok&idle)/max(ok.sum(),1):.0%} of its passes came that way; {tie.mean():.0f} of 100 copies end with exactly the same money")
print(f"   at least one of the three passes: {np.any(list(out.values()),0).mean():.1%}")
