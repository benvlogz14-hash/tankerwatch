"""One million rules: can any win over 60 % in EVERY measure, and keep it? Real fund prices (USO, BNO), and shuffled prices where winning is luck.
Fixed before the first run: learn to 2015, check 2016-2020, exam 2021-2026. A rule is 1 to 3 conditions; when all hold it owns the fund for H days.
Bar: over 60 % of trades, weeks, months, quarters and years with a position end in profit (after 0.15 % per trade side). python run.py prices.json"""
import sys,json,os; os.environ['OPENBLAS_NUM_THREADS']='1'
import numpy as np,pandas as pd
from multiprocessing import Pool
C=np.float32(.0015); SPAN={'week':5,'month':21,'quarter':63,'year':252}; HOLD=(1,3,5,10,20,40); NAMES=[]
def feats(p):
    lr=np.log(p).diff(); f={}
    for n in (1,2,3,5,10,20,40,60,120,250): f[f'move over {n} days']=lr.rolling(n).sum()
    for n in (10,20,50,100,200): f[f'price vs {n}-day average']=np.log(p/p.rolling(n).mean())
    for n in (5,10,20,60,120): f[f'swings over {n} days']=lr.rolling(n).std()
    for a,b in ((5,60),(10,120),(20,250)): f[f'swings {a} vs {b} days']=lr.rolling(a).std()/lr.rolling(b).std()
    for n in (20,60,250): f[f'distance from {n}-day top']=np.log(p/p.rolling(n).max()); f[f'distance from {n}-day bottom']=np.log(p/p.rolling(n).min())
    for n in (5,14,30): u=lr.clip(lower=0).rolling(n).mean(); f[f'share of up moves {n} days']=u/lr.abs().rolling(n).mean()
    for n in (20,60): f[f'falls vs rises {n} days']=(lr.clip(upper=0)**2).rolling(n).mean()/(lr**2).rolling(n).mean()
    f['weekday']=pd.Series(p.index.dayofweek,p.index); f['month of year']=pd.Series(p.index.month,p.index); return pd.DataFrame(f)
def world(p,cut):
    X=feats(p); cols=[];names=[]
    for c in X:
        q=np.nanquantile(X[c][:cut[0]],np.arange(.1,.95,.1))
        for i,t in enumerate(q): cols+= [(X[c]>t).to_numpy(),(X[c]<=t).to_numpy()]; names+=[f'{c} high (over {10*i+10}%)',f'{c} low (under {10*i+10}%)']
    ok=X.notna().all(axis=1).to_numpy(); return np.column_stack(cols)&ok[:,None],names,np.log(p).diff().fillna(0).to_numpy(np.float32)
def positions(B,rules,hold):
    s=B[:,rules[:,0]]&B[:,rules[:,1]]&B[:,rules[:,2]]; w=s.copy()
    for h in HOLD[1:]:
        m=hold>=h
        if m.any():
            c=np.cumsum(s[:,m],0,dtype=np.int32); d=c.copy(); hh=hold[m]
            for v in np.unique(hh): k=hh==v; d[v:,k]=c[v:,k]-c[:-v,k]
            if h==HOLD[1]: w[:,m]=d>0
    out=np.zeros_like(w); out[2:]=w[:-2]; return out
def score(w,lr,a,b,mint):
    w=w[a:b].copy(); w[-1]=False; r=lr[a:b,None]; prev=np.zeros_like(w); prev[1:]=w[:-1]; day=np.where(w,r,0)-C*(w^prev); T=len(w)
    cs=np.zeros((T+1,w.shape[1]),np.float32); np.cumsum(day,0,out=cs[1:]); cp=np.zeros((T+1,w.shape[1]),np.int32); np.cumsum(w,0,out=cp[1:]); res=[]
    st=np.nonzero((w&~prev).T); en=np.nonzero((~w&prev).T); n=np.bincount(st[0],minlength=w.shape[1]); g=cs[en[1]+1,en[0]]-cs[st[1],st[0]]; win=np.bincount(st[0],g>0,minlength=w.shape[1])
    res.append(win/np.maximum(n,1))
    for k in SPAN.values():
        i=np.arange(0,T-k+1,5); on=(cp[i+k]-cp[i])>0; res.append(((cs[i+k]-cs[i]>0)&on).sum(0)/np.maximum(on.sum(0),1))
    return np.array(res).T,n>=mint,cs[-1]
def job(a):
    p,cut,seed,n=a; rng=np.random.default_rng(seed); B,names,lr=world(p,cut); F=B.shape[1]; keep=[]; best=[]; cnt=0
    for _ in range(n//2500):
        r=rng.integers(0,F,(2500,3)); k=rng.integers(1,4,2500); r[k<2,1]=r[k<2,0]; r[k<3,2]=r[k<3,1]; h=rng.choice(HOLD,2500); w=positions(B[:cut[0]],r,h)
        m,en,tot=score(w,lr,0,cut[0],15); g=en&(m>.6).all(1); cnt+=int(en.sum()); j=np.nonzero(g)[0]
        if len(j):
            w=positions(B,r[j],h[j]); m2,e2,t2=score(w,lr,cut[0],cut[1],8); m3,e3,t3=score(w,lr,cut[1],len(lr),8)
            for x,y in enumerate(j): keep.append(dict(rule=[names[q] for q in dict.fromkeys(r[y])],hold=int(h[y]),learn=m[y].round(3).tolist(),check=m2[x].round(3).tolist() if e2[x] else None,exam=m3[x].round(3).tolist() if e3[x] else None,profit=[round(float(np.expm1(v)),3) for v in (tot[y],t2[x],t3[x])]))
    return cnt,keep
def cutof(p): return (int((p.index<'2016-01-01').sum()),int((p.index<'2021-01-01').sum()))
if __name__=='__main__':
    D=json.load(open(sys.argv[1])); P={k:pd.Series(v['close'],pd.to_datetime(v['date'])) for k,v in D.items()}; N=int(sys.argv[2]) if len(sys.argv)>2 else 500000; jobs=[];tag=[]
    for f,n in (('USO',N*3//5),('BNO',N*2//5)):
        c=cutof(P[f])
        for i in range(n//25000): jobs.append((P[f],c,[1,i,len(f),ord(f[0])],25000)); tag.append(('real',f,i))
    rng=np.random.default_rng(7); lr=np.log(P['USO']).diff().fillna(0).to_numpy(); T=len(lr)
    for i in range(N//25000):
        s=np.concatenate([lr[a:a+20] for a in rng.permutation(np.arange(0,T,20))])[:T]; q=pd.Series(100*np.exp(np.cumsum(s)),P['USO'].index); jobs.append((q,cutof(q),[2,i],25000)); tag.append(('shuffled','USO',i))
    with Pool(min(8,os.cpu_count())) as pool: R=pool.map(job,jobs,chunksize=1)
    out=[dict(kind=t[0],fund=t[1],world=t[2],scored=r[0],kept=r[1]) for t,r in zip(tag,R)]; json.dump(out,open(os.path.join(os.environ.get('OUT','.'),'million.json'),'w'))
    ok=lambda m:m is not None and min(m)>.6
    print('rules',sum(j[3] for j in jobs))
    for kind,f in (('real','USO'),('real','BNO'),('shuffled','USO')):
        o=[x for x in out if (x['kind'],x['fund'])==(kind,f)]; K=[k for x in o for k in x['kept']]; a=[k for k in K if ok(k['check'])]; b=[k for k in a if ok(k['exam'])]
        print(f"{kind} {f}: scored {sum(x['scored'] for x in o)}, over 60 in all five: learn {len(K)}, also check {len(a)}, also exam {len(b)}, also profit in exam {sum(k['profit'][2]>0 for k in b)}")
        if kind!='real': print(' per shuffled world, final:',sorted(sum(ok(k['check']) and ok(k['exam']) for k in x['kept']) for x in o))
    for f in P:
        p=P[f];c=cutof(p); l=np.log(p).diff().fillna(0).to_numpy(np.float32); 
        for nm,a,b in (('learn',0,c[0]),('check',c[0],c[1]),('exam',c[1],len(p))): m,_,t=score(np.ones((len(p),1),bool),l,a,b,1); print('hold',f,nm,m[0].round(2),round(float(np.expm1(t[0])),2))
