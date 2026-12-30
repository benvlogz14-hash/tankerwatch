"""Does the learner add anything beyond a plain 100-day average? python beyond.py PYSYSTEMTRADE_DIR [slides]
(prices, curve, weekly oil numbers and calendar; without Jeffrey's Yahoo file, so 1997 to 2023)"""
import sys,os; H=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,H+'/..')
import calls as c,re,numpy as np,pandas as pd
D,_,part,first=c.daily(sys.argv[1],'-'); s=open(c.__file__).read().split("if __name__=='__main__'")[0]; s=s.replace("avoid.append(g_.sum());","avoid.append(g_.sum()); KEEP[k]=pd.Series(po,p.index)[i:];"); g={'__file__':c.__file__,'__name__':'x','KEEP':{}}; exec(s,g)
C=.0015; own=lambda n:any(n.startswith(x) for x in ('gap','place','wildness')) or '-step move' in n
def learner(data,**k): g['KEEP'].clear(); g['world'](data,{'w':5},part,first,**k); return dict(g['KEEP'])
R={k:p.pct_change().fillna(0) for k,(p,_,_) in D.items()}
def earn(W): return pd.DataFrame({k:np.log1p(w*R[k].reindex(w.index))-C*w.diff().abs().fillna(0) for k,w in W.items()})
def avg(n,like): return {k:(D[k][0]>D[k][0].rolling(n).mean()).astype(float).shift(2).fillna(0).reindex(w.index) for k,w in like.items()}
def line(n,E,W): t=E.sum(); f=np.mean([1-np.exp((u.cumsum()-u.cumsum().cummax()).min()) for u in (E[k].dropna() for k in E)]); print(f"   {n:44} $1,000 -> {1000*np.exp(t.mean()):7,.0f}  worst fall {f:.0%}  in oil {np.mean([w.mean() for w in W.values()]):.0%}  a trade costs it {1-np.exp(-np.mean([C*w.diff().abs().sum() for w in W.values()])):.0%}"); return t.mean()
L=learner(D); hold={k:w*0+1 for k,w in L.items()}; A=avg(100,L)
q={k:(p.copy(),None,None) for k,(p,_,_) in D.items()}
print('1. THE SAME YEARS SIDE BY SIDE, 1997 to 2023'); line('holding',earn(hold),hold); l=line('learner: step out on a drop call',earn(L),L); a=line('100-day average',earn(A),A); both={k:L[k]*A[k] for k in L}; mean={k:(L[k]+A[k])/2 for k in L}; line('out when either says so',earn(both),both); line('half the money on each',earn(mean),mean)
al=[np.exp(earn(avg(n,L)).sum().mean())*1000 for n in range(20,301,10)]; print(f"   29 averages from 20 to 300 days: middle ${np.median(al):,.0f}, lowest ${min(al):,.0f}, highest ${max(al):,.0f}; the learner beats {np.mean(np.array(al)<1000*np.exp(l)):.0%} of them")
print('2. WHERE THEY DISAGREE. Average move of oil a year on those days, before costs'); Z=pd.concat([pd.DataFrame({'r':np.log1p(R[k].reindex(L[k].index)),'learner':np.where(L[k]>.5,'in','out'),'average':np.where(A[k]>.5,'in','out')}) for k in L]); t=Z.groupby(['learner','average']).r.agg(['mean','count','std'])
for i,v in t.iterrows(): print(f"   learner {i[0]:3} average {i[1]:3}: {252*v['mean']:+.0%} a year on {v['count']/len(Z):.0%} of days (give or take {2*252*v['std']/np.sqrt(v['count']/2.5):.0%})")
d=(earn(L)-earn(A)).mean(axis=1).fillna(0); y=d.groupby(d.index.year).sum(); rng=np.random.default_rng(2); b=np.array([rng.choice(y,len(y)).sum() for _ in range(20000)])
print(f"3. LEARNER AGAINST THE 100-DAY AVERAGE: total {np.exp(y.sum()):.2f} times as much; by luck of the years anything from {np.exp(np.quantile(b,.025)):.2f} to {np.exp(np.quantile(b,.975)):.2f}; ahead in {np.mean(y>0):.0%} of years; without its best year {np.exp(y.sum()-y.max()):.2f} ({y.idxmax()})")
keep=lambda f:{k:(p,[o[i] for i in range(len(n)) if f(n[i])],[m for m in n if f(m)]) for k,(p,o,n) in D.items()}
print('4. WHAT DOES IT LIVE ON?'); num=lambda n:int(re.search(r'\d+',n.replace('wildness now','wildness 10'))[0]); short=lambda n:own(n) and num(n)<=21; W0=None
for n,f in (('only its own prices',own),('own prices, moves up to a month only',short),('own prices, longer than a month only',lambda n:own(n) and not short(n)),('everything but its own prices',lambda n:not own(n))): W=learner(keep(f)); line(n,earn(W),W); W0=W0 or W
d=(earn(W0)-earn(A)).mean(axis=1).fillna(0); y=d.groupby(d.index.year).sum(); b=np.array([rng.choice(y,len(y)).sum() for _ in range(20000)]); print(f"   own prices only against the 100-day average: {np.exp(y.sum()):.2f} times as much, by luck of the years {np.exp(np.quantile(b,.025)):.2f} to {np.exp(np.quantile(b,.975)):.2f}, without its best year {np.exp(y.sum()-y.max()):.2f}")
N=int(sys.argv[2]) if len(sys.argv)>2 else 40
print(f'5. A FAIRER LUCK TEST: its own prices stay in place, only the other facts slide ({N} times). Is the extra material worth anything?'); x=[]
for i in range(N):
    e={}
    for k,(p,o,n) in D.items(): sh=int((i+1)/(N+1)*len(p)); e[k]=(p,[v if own(m) else np.roll(np.asarray(v),sh) for v,m in zip(o,n)],n)
    W=learner(e); x.append(earn(W).sum().mean())
x=np.array(x); print(f"   real material ${1000*np.exp(l):,.0f}; wrong-day material, middle ${1000*np.exp(np.median(x)):,.0f}, range ${1000*np.exp(x.min()):,.0f} to ${1000*np.exp(x.max()):,.0f}; the real one beats {np.mean(x<l):.0%}")
print('6. PEEKING. New prices from 2010 on: do positions before 2010 move?'); rng=np.random.default_rng(4); cut=pd.Timestamp('2010-01-01'); P2={k:p.where(p.index<cut,p*np.exp(np.cumsum(np.where(p.index>=cut,rng.normal(0,.03,len(p)),0)))) for k,(p,_,_) in D.items()}
import run; m0=run.markets; change=lambda X,Y:max(float((X[k][:'2009-12-31']-Y[k][:'2009-12-31']).abs().max()) for k in X)
def load(new): run.markets=(lambda d:{k:m.assign(r=P2[k].pct_change().fillna(m.r.iloc[0])) for k,m in m0(d).items()}) if new else m0; return c.daily(sys.argv[1],'-')[0]
D2=load(1); W=learner(D2); print(f"   as built: largest change {change(L,W):.2f} (the list of facts is chosen on all years: a fact must be true on 2 to 98 % of ALL days)")
old=c.facts
def early(x): x=pd.DataFrame(x); o=[];n=[];z=x.index<'1997'; [(o.append(b),n.append(f'{k} {w} {q:g}')) for k,v in x.items() for q in (-1.5,-1,-.5,0,.5,1,1.5) for w,b in (('over',(v>q).to_numpy()),('under',(v<q).to_numpy())) if .02<b[z].mean()<.98]; return o,n
c.facts=early; X,Y=learner(load(0)),learner(load(1)); print(f"   list chosen on the years before 1997: largest change {change(X,Y):.2f}"); line('learner with that list',earn(X),X)
