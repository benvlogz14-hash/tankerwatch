"""Try to break the two best textbook trend rules. python break_trend.py long.json"""
import sys; sys.argv=[sys.argv[0],sys.argv[1]]
from test import *
A={'channel 55/20':R['trend: new 55-day high, out at 20-day low'],'average 1,3,12':R['trend: average of 1, 3, 12 months (monthly)'],'holding':R['just holding']}
def one(p,fn,a='1900',c=None):
    global C; k=np.asarray(p.index>=a)&(np.arange(len(p))>=260); w=fn(p).to_numpy(float); return w,p.pct_change().fillna(0).to_numpy(),k
print('1. Other markets, all their years: $1,000 becomes (worst fall)')
for grp in ('USO BNO DBO UGA UNG','HO=F RB=F NG=F','XLE OIH XOP','XOM CVX HAL SLB OXY COP MUR APA EOG VLO','^GSPC'):
    for s in grp.split():
        o=[]
        for n,fn in A.items(): w,r,k=one(P[s],fn); e,d,sh,m,y=stats(run(w,r)[k],np.roll(w,2)[k]>0); o.append(f"{n} {1000*e:,.0f} ({d:.0%}, steady {sh:.2f})")
        print(f"  {s:6}",' | '.join(o))
print('2. Nearby settings of the channel, USO+BNO half each since 2011-08: $1,000 becomes / worst fall')
def both(fn,cost=.0015,shift=None):
    import test; test.C=cost; x=0
    for s in ('USO','BNO'):
        p=P[s]; w=fn(p); r=p.pct_change().fillna(0); k=p.index>='2011-08-01'; ww=w[k].to_numpy(float); ww=ww if shift is None else np.roll(ww,shift); x=x+test.run(ww,r[k].to_numpy())/2
    return x
import test
for a in (20,40,55,70,100,150): print('  high',a,' '.join(f"low{b}: {1000*np.prod(1+x):,.0f}/{stats(x,x!=0)[1]:.0%}" for b in (10,20,30,50) if b<=a for x in [both(lambda p:channel(p,a,b))]))
print('3. Costs per side:',{f'{c:.2%}':{n:round(1000*float(np.prod(1+both(fn,c)))) for n,fn in A.items()} for c in (.0005,.0015,.003,.005)})
print('4. Luck, USO+BNO together, same shift for both:')
T=int((P['USO'].index>='2011-08-01').sum())
for n in list(A)[:2]:
    e=np.prod(1+both(A[n])); l=np.array([np.prod(1+both(A[n],shift=int(q))) for q in np.random.default_rng(4).integers(60,T-60,400)]); print('  ',n,f"beats {np.mean(l<e):.0%} of 400 copies")
print('5. Trades, win share, average win and loss (channel):')
for s in ('USO','BNO'):
    p=P[s]; w=channel(p,55,20).to_numpy(); x=run(w,p.pct_change().fillna(0).to_numpy()); l=np.zeros_like(w); l[2:]=w[:-2]; g=np.flatnonzero(np.diff(np.append(0,l))!=0); t=[np.prod(1+x[a:b+1])-1 for a,b in zip(g[::2],np.append(g[1::2],len(x)-1))]; t=np.array(t); print(f"  {s}: {len(t)} trades, {np.mean(t>0):.0%} won, average win {t[t>0].mean():+.1%}, average loss {t[t<0].mean():+.1%}")
print('6. $1,000 in USO+BNO by year:'); ix=P['USO'].index[P['USO'].index>='2011-08-01']
for n,fn in A.items(): print('  ',n,{int(y):f"{np.prod(1+v)-1:+.0%}" for y,v in pd.Series(both(fn),ix).groupby(ix.year)})
