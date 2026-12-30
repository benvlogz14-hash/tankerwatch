"""Is the new Race rule (week-ahead call from price facts only) solid, or does it hang on the exact list of facts? Same learner, same years, only the list changes a little.
python shake.py PYSYSTEMTRADE_DIR      (1997 to 2023, without Jeffrey's Yahoo file)"""
import sys,os; H=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,H+'/..')
import calls as c,numpy as np,pandas as pd
D,_,part,first=c.daily(sys.argv[1],'-'); STEPS=(1,2,3,5,10,21,63,126,252); P={k:v[0] for k,v in D.items()}
s=open(c.__file__).read().split("if __name__=='__main__'")[0].replace("avoid.append(g_.sum());","avoid.append(g_.sum()); KEEP[k]=g_;"); g={'__file__':c.__file__,'__name__':'x','KEEP':{}}; exec(s,g)
def go(steps=STEPS,vol=60,drop=lambda n:False,since=None,without=None):
    d={}
    for k,p in P.items():
        if k==without: continue
        p=p[since:]; o,n=c.facts(pd.DataFrame(c.own(p,steps,vol))); i=[j for j,m in enumerate(n) if not drop(m)]; d[k]=(p,[o[j] for j in i],[n[j] for j in i])
    g['KEEP'].clear(); g['world'](d,{'w':5},part,first); K=g['KEEP']; f=lambda a,b:1000*np.exp(np.mean([x[a:b].sum() for x in K.values()])); return f('1997','2023'),f('1997','2010'),f('2011','2023')
def many(lab,L):
    x=np.array(L); print(f"{lab:46} {len(x):3} versions: middle ${np.median(x[:,0]):7,.0f}, from ${x[:,0].min():7,.0f} to ${x[:,0].max():7,.0f} | 1997-2010 middle ${np.median(x[:,1]):6,.0f} | 2011-2023 middle ${np.median(x[:,2]):6,.0f}",flush=True); return x
hold=lambda a,b:1000*np.exp(np.mean([np.log1p(p.pct_change().fillna(0))[a:b].sum() for p in P.values()]))
def avg(n,a,b): return 1000*np.exp(np.mean([(np.log1p(w*p.pct_change().fillna(0))-.0015*w.diff().abs().fillna(0))[a:b].sum() for p in P.values() for w in [(p>p.rolling(n).mean()).astype(float).shift(2).fillna(0)]]))
Y=(('1997','2023'),('1997','2010'),('2011','2023')); print('holding',[round(hold(*y)) for y in Y],'| 100-day average',[round(avg(100,*y)) for y in Y],'| 50 to 200 days, middle',[round(np.median([avg(n,*y) for n in range(50,201,10)])) for y in Y])
base=go(); print('as in the app',[round(v) for v in base]); A=[]
A+=[*many('leave out one length',[go(tuple(z for z in STEPS if z!=q)) for q in STEPS])]
A+=[*many('leave out one kind of fact',[go(drop=lambda n,w=w:w in n) for w in ('move','gap','place','wildness')])]
A+=[*many('leave out one line (-1.5 to 1.5)',[go(drop=lambda n,w=w:n.endswith(f' {w:g}')) for w in (-1.5,-1,-.5,0,.5,1,1.5)])]
A+=[*many('normal swing over 40, 50, 80, 100 days',[go(vol=v) for v in (40,50,80,100)])]
rng=np.random.default_rng(8); A+=[*many('every length moved a little (up to 15 %)',[go(tuple(sorted({max(1,int(round(z*rng.uniform(.85,1.15)))) for z in STEPS[:0]+(1,2,3)}|{int(round(z*rng.uniform(.85,1.15))) for z in STEPS[3:]}))) for _ in range(20)])]
A=np.array(A); print(f"\nall {len(A)} small changes: beat holding {np.mean(A[:,0]>hold(*Y[0])):.0%}, beat the 100-day average {np.mean(A[:,0]>avg(100,*Y[0])):.0%}, as good as the version in the app {np.mean(A[:,0]>=base[0]):.0%}; middle ${np.median(A[:,0]):,.0f}")

print('\nWhat it learned from'); print('   first prices:',{k:str(p.index[0].date()) for k,p in P.items()})
for y in (1984,1985,1986,1987,1988,1989,1990,1991): x=go(since=str(y)); print(f"   learning starts in {y}: ${x[0]:7,.0f} | 1997-2010 ${x[1]:6,.0f} | 2011-2023 ${x[2]:6,.0f}",flush=True)
for k in P:                                       # learn without one market, then compare the other three with holding and with the average on the same three
    x=go(without=k); q=[P[j].pct_change().fillna(0) for j in P if j!=k]; h=1000*np.exp(np.mean([np.log1p(r)['1997':].sum() for r in q])); print(f"   without {k}: ${x[0]:7,.0f} against ${h:6,.0f} holding",flush=True)
