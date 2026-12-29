"""Second study: one rule for the whole oil business, learned from 1962 on. python decades.py long.json RULES real|shuffled
Fixed before the run: learn to 2005 on 11 oil companies, check 2006-2015 on companies and oil funds, exam 2016-2026 on companies and, apart, on USO+BNO.
Same rules, costs and bar as run.py; wins are pooled over the markets. 'shuffled' mixes the days of every market (blocks of 20 days): there winning is luck."""
import os; os.environ['OPENBLAS_NUM_THREADS']='1'
import sys,json,numpy as np,pandas as pd
from multiprocessing import Pool
from run import world,positions,C,SPAN,HOLD
CO='XOM CVX BP HAL SLB OXY COP MUR APA EOG VLO'.split(); FU='XLE OIH XOP UGA UNG DBO USO BNO'.split(); OIL=['USO','BNO']; L,K='2006-01-01','2016-01-01'
def load(path,kind,seed):
    D=json.load(open(path)); rng=np.random.default_rng([99,seed]); P={s:pd.Series(D[s]['close'],pd.to_datetime(D[s]['date'])) for s in CO+FU}
    if kind=='shuffled':      # one new order for all markets, so companies still move together (Donald's finding); mixed between market starts and eras
        days=pd.DatetimeIndex(sorted(set().union(*[p.index for p in P.values()]))); cut=sorted({0,len(days),*days.searchsorted([p.index[0] for p in P.values()]),*days.searchsorted(pd.to_datetime([L,K]))}); o=[]
        for x,y in zip(cut,cut[1:]): o+=[np.arange(a,min(a+20,y)) for a in rng.permutation(np.arange(x,y,20))]
        o=np.concatenate(o)
        for s,p in P.items(): l=np.log(p).diff().reindex(days).fillna(0).to_numpy()[o]; k=days>=p.index[0]; P[s]=pd.Series(100*np.exp(np.cumsum(l[k])),days[k])
    return P
def count(w,lr,a,b):
    w=w[a:b].copy(); w[-1]=False; prev=np.zeros_like(w); prev[1:]=w[:-1]; day=np.where(w,lr[a:b,None],0)-C*(w^prev); T,R=w.shape
    cs=np.zeros((T+1,R),np.float32); np.cumsum(day,0,out=cs[1:]); cp=np.zeros((T+1,R),np.int32); np.cumsum(w,0,out=cp[1:]); st=np.nonzero((w&~prev).T); en=np.nonzero((~w&prev).T)
    g=cs[en[1]+1,en[0]]-cs[st[1],st[0]]; W=[np.bincount(st[0],g>0,minlength=R)]; N=[np.bincount(st[0],minlength=R)]
    for k in SPAN.values(): i=np.arange(0,T-k+1,5); on=(cp[i+k]-cp[i])>0; W.append(((cs[i+k]-cs[i]>0)&on).sum(0)); N.append(on.sum(0))
    return np.array(W,float),np.array(N,float),cs[-1],cp[-1]/T
def job(a):
    path,kind,seed,n=a; P=load(path,kind,seed); M={}
    for s,p in P.items():
        c=(int((p.index<L).sum()),int((p.index<K).sum())); M[s]=(*world(p,(c[0] if s in CO else c[1],0)),c)
    F=next(iter(M.values()))[0].shape[1]; names=M['XOM'][1]; rng=np.random.default_rng([5,seed]); keep=[]; scored=0
    def pool(ms,r,h,era):
        W=N=0; t=[];inn=[]
        for s in ms:
            B,_,lr,c=M[s]; lo,hi={'learn':(0,c[0]),'check':(c[0],c[1]),'exam':(c[1],len(lr))}[era]; pre=max(0,lo-60); w=positions(B[pre:hi],r,h); x=count(w,lr[pre:hi],lo-pre,hi-pre); W=W+x[0]; N=N+x[1]; t.append(x[2]); inn.append(x[3])
        return (W/np.maximum(N,1)).T,N[0],np.expm1(np.array(t)).mean(0),np.mean(inn,0)
    for _ in range(n//1250):
        r=rng.integers(0,F,(1250,3)); k=rng.integers(1,4,1250); r[k<2,1]=r[k<2,0]; r[k<3,2]=r[k<3,1]; h=rng.choice(HOLD,1250)
        m,nt,_,_=pool(['XOM','HAL'],r,h,'learn'); j=np.nonzero((nt>=15)&(m>.55).all(1))[0]; scored+=int((nt>=15).sum())      # quick look first, then all companies
        if not len(j): continue
        m,nt,t,q=pool(CO,r[j],h[j],'learn'); g=(nt>=60)&(m>.6).all(1); j=j[g]; m=m[g]; t=t[g]; q=q[g]
        if not len(j): continue
        o={'learn':(m,nt[g],t,q),'check':pool(CO+[f for f in FU if f not in OIL],r[j],h[j],'check'),'exam':pool(CO,r[j],h[j],'exam'),'oil':pool(OIL,r[j],h[j],'exam')}
        for x,y in enumerate(j): keep.append(dict(rule=[names[z] for z in dict.fromkeys(r[y])],hold=int(h[y]),**{e:dict(win=v[0][x].round(3).tolist(),trades=int(v[1][x]),profit=round(float(v[2][x]),3),time_in=round(float(v[3][x]),3)) for e,v in o.items()}))
    return scored,keep
if __name__=='__main__':
    path,n,kind=sys.argv[1],int(sys.argv[2]),sys.argv[3]; per=int(sys.argv[4]) if len(sys.argv)>4 else 12500
    with Pool(int(os.environ.get('W','4'))) as pool: R=pool.map(job,[(path,kind,i,per) for i in range(n//per)],chunksize=1)
    A=[k for r in R for k in r[1]]; json.dump(dict(rules=n,scored=sum(r[0] for r in R),kept=A,per=[len(r[1]) for r in R]),open(f"{os.environ.get('OUT','.')}/decades-{kind}.json",'w'))
    ok=lambda v,m=8:v['trades']>=m and min(v['win'])>.6; b=[k for k in A if ok(k['check'],60)]; c=[k for k in b if ok(k['exam'],60)]; d=[k for k in c if ok(k['oil'])]
    print(kind,'rules',n,'enough trades',sum(r[0] for r in R),'| over 60 everywhere: learn',len(A),'check',len(b),'exam companies',len(c),'exam USO+BNO',len(d),'| exam oil straight from check',sum(ok(k['oil']) for k in b),'too few oil trades',sum(k['oil']['trades']<8 for k in b))
    P=load(path,kind,0)
    if kind=='real':
        for e,ms in (('learn',CO),('check',CO+FU[:-2]),('exam',CO),('oil',OIL)):
            W=N=0
            for s in ms:
                l=np.log(P[s]).diff().fillna(0).to_numpy(np.float32); c=(int((P[s].index<L).sum()),int((P[s].index<K).sum())); lo,hi={'learn':(0,c[0]),'check':c}.get(e,(c[1],len(l))); x=count(np.ones((len(l),1),bool),l,lo,hi); W=W+x[0];N=N+x[1]
            print(' just holding',e,(W/N)[1:,0].round(2))
