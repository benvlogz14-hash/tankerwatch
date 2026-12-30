"""A second million, a different kind of rule: weekly US oil numbers, switch cost, and the four fuels against each other. No price patterns of the fund itself.
Same trades, costs, holding times and bar as ../run.py (its own code does the scoring): over 60 % of trades, weeks, months, quarters AND years in profit.
Fixed before the first run: learn to 2015, check 2016-2020, exam 2021 to April 2024 (where these fuel files end). 250,000 different rules, each tried on 4 fuels.
Shuffled: the same rules and signals, but the days' price moves are mixed in blocks of 20 inside each period, the same way for all fuels. There winning is luck.
From the repository root: python results/arena/exam/million/donald/second.py [rules]"""
import os,sys,json; os.environ['OPENBLAS_NUM_THREADS']='1'
H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[os.path.dirname(H),'.']
import numpy as np,pandas as pd
from multiprocessing import Pool
from run import positions,score,HOLD
from tankerwatch.research.stocks import features,on_days
FUEL=('crude','heating','gasoline','natgas'); WORLDS=20; read=lambda f:pd.read_csv(f,parse_dates=[0],index_col=0)
def data():
    P={'crude':read('results/blind/wti-fund-like.csv').Price}; G={}
    for f in FUEL[1:]: d=read(f'results/arena/exam/school/{f}.csv'); P[f]=d.price; G[f]=d.gap
    return P,G,features(read('results/blind/eia-weekly.csv'))
def world(f,P,G,W):
    p=P[f]; X={f'weekly {c}':v for c,v in on_days(W,p.index).items()}
    for g,v in G.items(): v=v.reindex(p.index).ffill(limit=5); X[f'switch cost {g}']=v; X[f'switch cost {g} 20-day average']=v.rolling(20).mean()
    for o in FUEL:
        if o==f: continue
        x=np.log(p/P[o].reindex(p.index).ffill(limit=5))
        for n in (5,20,60,120): X[f'{f} against {o}, {n} days']=x-x.shift(n)
        X[f'{f} away from {o}, 60 days']=(x-x.rolling(60).mean())/x.rolling(60).std()
    cut=(int((p.index<'2016-01-01').sum()),int((p.index<'2021-01-01').sum())); cols=[];names=[]
    for n,v in X.items():
        v=v.to_numpy(float); q=np.nanquantile(v[:cut[0]],np.arange(.1,.95,.1))
        for i,t in enumerate(q): cols+=[v>t,v<=t]; names+=[f'{n} high (over {10*i+10}%)',f'{n} low (under {10*i+10}%)']
    return np.column_stack(cols),names,np.log(p).diff().fillna(0).to_numpy(np.float32),cut
def book(F,n):
    """n different rules: every single condition with every holding time, then a third pairs, two thirds triples."""
    r=np.array([(a,a,a,h) for a in range(F) for h in HOLD]); rng=np.random.default_rng(11); have=np.unique(r,axis=0)
    while len(have)<n:
        x=rng.integers(0,F,(n,3)); two=rng.random(n)<1/3; x[two,2]=x[two,1]; x.sort(axis=1); x=x[(x[:,0]!=x[:,2])]
        have=np.unique(np.vstack([have,np.column_stack([x,rng.choice(HOLD,len(x))])]),axis=0)
    single=have[(have[:,0]==have[:,2])]; rest=have[(have[:,0]!=have[:,2])]; return rng.permutation(np.vstack([single,rng.permutation(rest)[:n-len(single)]]))
def mix(lr,index,cut,w):
    """Mix blocks of 20 calendar days inside learn, check and exam; every fuel gets the same order."""
    cal=pd.bdate_range('1985-01-01','2024-04-30'); pos=cal.get_indexer(index,method='nearest'); out=lr.copy(); rng=np.random.default_rng([3,w]); order=rng.permutation(len(cal)//20+1).argsort()
    for a,b in ((0,cut[0]),(cut[0],cut[1]),(cut[1],len(lr))): out[a:b]=lr[a:b][np.lexsort((pos[a:b],order[pos[a:b]//20]))]
    return out
def job(a):
    f,w,rules=a; B,names,lr,cut=world(f,*data())
    if w is not None: lr=mix(lr,data()[0][f].index,cut,w)
    keep=[];n=0
    for i in range(0,len(rules),2500):
        r,h=rules[i:i+2500,:3],rules[i:i+2500,3]; m,en,t=score(positions(B[:cut[0]],r,h),lr,0,cut[0],15); n+=int(en.sum()); j=np.nonzero(en&(m>.6).all(1))[0]
        if not len(j): continue
        o=positions(B,r[j],h[j]); e=[score(o,lr,*c,8) for c in (cut,(cut[1],len(lr)))]
        for x,y in enumerate(j): keep.append(dict(fuel=f,rule=[names[q] for q in dict.fromkeys(r[y].tolist())],hold=int(h[y]),learn=m[y].round(3).tolist(),**{k:(v[0][x].round(3).tolist() if v[1][x] else None) for k,v in zip(('check','exam'),e)},profit=[round(float(np.expm1(v)),3) for v in (t[y],e[0][2][x],e[1][2][x])]))
    return n,keep
if __name__=='__main__':
    N=int(sys.argv[1]) if len(sys.argv)>1 else 250000; D=data(); F={f:world(f,*D)[0].shape[1] for f in FUEL}; assert len(set(F.values()))==1; R=book(F['crude'],N); parts=np.array_split(R,WORLDS)
    jobs=[(f,w,p) for real in (1,0) for f in FUEL for w,p in ((None if real else i,p) for i,p in enumerate(parts))]
    with Pool(os.cpu_count()) as pool: out=pool.map(job,jobs,chunksize=1)
    ok=lambda m:m is not None and min(m)>.6; print(f"{len(R)} different rules from {F['crude']} conditions, on 4 fuels = {4*len(R)} tries on real prices and {4*len(R)} on shuffled"); final=[]
    for kind in ('real','shuffled'):
        tot=np.zeros(5,int)
        for f in FUEL:
            o=[x for j,x in zip(jobs,out) if j[0]==f and (j[1] is None)==(kind=='real')]; K=[k for x in o for k in x[1]]; a=[k for k in K if ok(k['check'])]; b=[k for k in a if ok(k['exam'])]; s=[sum(x[0] for x in o),len(K),len(a),sum(k['exam'] is not None for k in a),len(b)]; tot+=s; final+=[dict(kind=kind,**k) for k in a]
            print(f"{kind:9}{f:9} enough trades {s[0]:7}, over 60 in all five: learn {s[1]:5}, also check {s[2]:4} (of these {s[3]} traded 8+ times in the exam), also exam {s[4]}")
        print(f"{kind:9}{'ALL':9} enough trades {tot[0]:7}, learn {tot[1]:5}, check {tot[2]:4} ({tot[3]}), exam {tot[4]}")
    json.dump(final,open(H+'/second.json','w'),indent=0)
    for f in FUEL:
        _,_,lr,c=world(f,*D); print('just holding',f,*[score(np.ones((len(lr),1),bool),lr,a,b,1)[0][0].round(2).tolist() for a,b in ((0,c[0]),c,(c[1],len(lr)))])
