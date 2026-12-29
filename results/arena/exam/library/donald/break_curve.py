"""Donald's check of the curve rule: own oil only while the next futures month is cheaper than this one.
From the repository root: python results/arena/exam/library/donald/break_curve.py   (seconds; uses only files in the repository)"""
import sys; sys.path.insert(0,'.')
import numpy as np,pandas as pd
from tankerwatch.trading import race as R
rd=lambda f,c:pd.read_csv(f,parse_dates=[0],index_col=0)[c]; C=.0015
q=rd('results/blind/wti-fund-like.csv','Price'); gap=rd('results/arena/exam/library/curve.csv','gap').reindex(q.index).ffill(); br=rd('results/blind/brent-daily.csv','Price')
def run(w,r,c=C): l=np.zeros_like(w); l[2:]=w[:-2]; p=np.zeros_like(l); p[1:]=l[:-1]; return l*r-np.abs(l-p)*c
def fall(x): e=np.cumprod(1+x); return 1-(e/np.maximum.accumulate(np.append(1,e))[1:]).min()
k=np.asarray(q.index>='1986-06-01'); r=q.pct_change().fillna(0).to_numpy(); g=gap.to_numpy(); on=(g<0).astype(float); rng=np.random.default_rng(8); end=lambda x:float(np.prod(1+x))
base,hold=run(on,r)[k],r[k]; ix=q.index[k]
def luck(w,r,n=1000,c=C): sh=rng.integers(120,len(w)-120,n); return np.mean([end(run(np.roll(w,int(s)),r,c))<end(run(w,r,c)) for s in sh])
print(f"0. Same result as Jeffrey: ${1000*end(base):,.0f}, holding ${1000*end(hold):,.0f}")
print('1. SHARED ERROR? If the two files shared bad days, waiting longer or leaving out days near a month switch would kill it')
for d in (0,1,3,5,10): print(f"   traded {d} days later still: ${1000*end(run(np.append(np.zeros(d),on[:len(on)-d]),r)[k]):,.0f}",end=';')
big=np.zeros(len(r),bool); dg=np.abs(np.diff(np.append(g[0],g))); big[dg>.02]=True; near=np.convolve(big,np.ones(7),'same')>0; w=pd.Series(np.where(near,np.nan,on)).ffill().to_numpy(); print(f"\n   ignoring the signal around sudden jumps of the curve ({near[k].mean():.0%} of days): ${1000*end(run(w,r)[k]):,.0f}")
print('2. IS THE LUCK TEST FAIR TO A SLOW SIGNAL? 300 made-up on/off signals with the same lengths of on and off, in random order, on the real prices')
ed=np.flatnonzero(np.diff(on[k]))+1; seg=np.split(on[k],ed); A=[len(s) for s in seg if s[0]]; B=[len(s) for s in seg if not s[0]]; h=[]
for _ in range(300):
    a,b=rng.permutation(A),rng.permutation(B); s=[]
    for i in range(max(len(a),len(b))): s+=[np.ones(a[i])] if i<len(a) else []; s+=[np.zeros(b[i])] if i<len(b) else []
    z=np.roll(np.concatenate(s),int(rng.integers(0,k.sum()))); h.append((end(run(z,hold)),luck(z,hold,100)))
h=np.array(h); print(f"   reach 95 %: {np.mean(h[:,1]>=.95):.1%} (should be 5 %), 99 %: {np.mean(h[:,1]>=.99):.1%} (1 %). The real rule makes more than {np.mean(h[:,0]<end(base)):.1%} of them")
print('3. WHERE DOES THE EDGE COME FROM? The long stays out of oil that helped most'); l=np.zeros(k.sum()); l[2:]=on[k][:-2]; e=np.flatnonzero(np.diff(l))+1; S=[]
for a,b in zip(np.append(0,e),np.append(e,len(l))):
    if not l[a]: S.append((end(hold[a:b])-1,a,b))
S.sort(); adv=end(base)/end(hold); left=adv
for n,(v,a,b) in enumerate(S[:5],1): left*=1+v; print(f"   {n}. {ix[a].date()} to {ix[b-1].date()}: holding made {v:+.0%}; without this and those above the rule makes {left:.1f} times holding (with all: {adv:.1f})")
print('4. THE LINE. $1,000 becomes, for lines from -1 % to +1 % (0 is the rule):',{f'{x:+.1%}':round(1000*end(run((g<x).astype(float),r)[k])) for x in np.arange(-.01,.0101,.002).round(3)},'| holding',round(1000*end(hold)))
print('5. THE SAME RULE ON FUELS IT WAS NOT PICKED ON. $1,000 becomes (worst fall) | holding | in the fund | beats luck')
for f in ('heating','gasoline','natgas'):
    p,c=(rd(f'results/arena/exam/school/{f}.csv',x) for x in ('price','gap')); w=(c.ffill()<0).to_numpy(float); z=p.pct_change().fillna(0).to_numpy(); x=run(w,z); print(f"   {f:9}{p.index[0].year}-{p.index[-1].year} {1000*end(x):8,.0f} ({fall(x):.0%}) | {1000*end(z):8,.0f} ({fall(z):.0%}) | {w.mean():.0%} | {luck(w,z):.0%}")
print('6. THE RACE with the real Race code\'s lucky copies, started on every past day from 2007 (US curve for both funds, physical Brent)')
H=R._history(); print('   history file matches curve.csv:',bool(np.array_equal(H,(rd('results/arena/exam/library/curve.csv','gap')<0).to_numpy(float))),f'| its copies run out of history after day {len(H)-800-int(R.SHIFTS.max())*11}')
P=pd.DataFrame({'USO':q,'BNO':br}).dropna(); G=P.pct_change().fillna(0).to_numpy(); s=pd.Series(on,q.index).reindex(P.index).to_numpy(); n=65; copy=np.column_stack([H[800+int(x)*11:800+int(x)*11+n] for x in R.SHIFTS]); res=[]
for t in range(int((P.index<'2007-01-01').sum()),len(P)-n):
    z=G[t:t+n].copy(); z[0]=0; f=lambda w:np.prod(1+np.mean([R.growth(w,z[:,i]) for i in (0,1)],0),0); m,ho,c=f(s[t:t+n]),f(np.ones(n)),f(copy); u=s[t:t+n-2].mean(); res.append((m>ho,(m>c).sum()>=95,u==1,u==0,(m>c).sum(),np.mean((c>ho)&(np.searchsorted(np.sort(c),c)>=95))))
res=np.array(res,float); print(f"   passes {np.mean((res[:,0]>0)&(res[:,1]>0)):.1%} (a lucky copy {res[:,5].mean():.1%}); ahead of holding {res[:,0].mean():.0%}; in oil every day (then it equals holding and cannot win) {res[:,2].mean():.0%}; out every day {res[:,3].mean():.0%}, and then beats at most {res[res[:,3]>0,4].max():.0f} of 100 copies")
