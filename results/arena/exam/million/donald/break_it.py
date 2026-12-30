"""Donald's check of ../run.py and ../decades.py. Needs no price files. python results/arena/exam/million/donald/break_it.py"""
import os,sys; H=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,os.path.dirname(H))
import numpy as np,pandas as pd
from run import positions,score,world,HOLD
from decades import count
# 1 peeking: change the future, the past positions must not move
rng=np.random.default_rng(1); T=3000; idx=pd.bdate_range('2006-04-10',periods=T); l=rng.normal(0,.02,T); l2=l.copy(); l2[2500:]=rng.normal(0,.05,500); W=[]
for x in (l,l2): B,names,_=world(pd.Series(100*np.exp(np.cumsum(x)),idx),(2000,2300)); r=np.random.default_rng(2).integers(0,B.shape[1],(3000,3)); h=np.random.default_rng(3).choice(HOLD,3000); W.append(positions(B,r,h))
print('1. peeking: positions up to 2 days after the change identical:',bool((W[0][:2502]==W[1][:2502]).all()),'| later ones differ:',bool((W[0][2502:]!=W[1][2502:]).any()))
# 2 how many rules were really tried: the script's own dice, thrown again
F=B.shape[1]; real=0
for f,n in (('USO',300000),('BNO',200000)):
    seen=set()
    for i in range(n//25000):
        g=np.random.default_rng([1,i,len(f),ord(f[0])])
        for _ in range(10):
            r=g.integers(0,F,(2500,3)); k=g.integers(1,4,2500); r[k<2,1]=r[k<2,0]; r[k<3,2]=r[k<3,1]; h=g.choice(HOLD,2500); seen|={(*sorted(set(a)),int(b)) for a,b in zip(r.tolist(),h)}
    print(f'2. {f}: {n} throws, {len(seen)} different rules'); real+=len(seen)
print('   real prices:',real,'different; the other 500000 throws of the million were on shuffled prices')
# 3 how good must a rule be to pass? 5.5 exam years, half the time in the fund, 20 days in, 20 days out, oil's size of moves
def chance(s,T=1386,n=1500,v=.022):
    lr=rng.normal(s*v/252**.5,v,(T,n)).astype(np.float32); w=np.array([(np.arange(T)+rng.integers(0,40))//20%2==0 for _ in range(n)]).T; ok=0
    for i in range(n): m,_,_=score(w[:,[i]],lr[:,i],0,T,1); ok+=(m[0]>.6).all()
    return ok/n
print('3. steadiness while in the fund -> chance to pass the exam alone:',{s:f'{chance(s):.0%}' for s in (0,.5,1,1.5,2,3,4)})
# 4 decades.py mixes each market in its own order, but real oil companies move together: pooled luck looks smaller than it is
def spread(together,n=400,M=11,T=2500,c=.6):
    out=[]
    for _ in range(n):
        z=rng.normal(0,1,(T,1)) if together else rng.normal(0,1,(T,M)); lr=((c**.5*z+(1-c)**.5*rng.normal(0,1,(T,M)))*.02).astype(np.float32); W=N=0; w=(np.arange(T)//20%2==0)[:,None]
        for m in range(M): x=count(w.copy(),lr[:,m],0,T); W=W+x[0];N=N+x[1]
        out.append((W/N)[:,0])
    return np.array(out)
a,b=spread(True),spread(False); print('4. share of know-nothing rules over 60 % by luck, 11 companies pooled, months / quarters / years: moving together',(a>.6).mean(0)[2:].round(3),'mixed apart',(b>.6).mean(0)[2:].round(3))
