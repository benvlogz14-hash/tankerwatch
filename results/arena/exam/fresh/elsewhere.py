"""Round 5, Jeffrey's part: does "who bets on it" (CFTC) help OUTSIDE oil? 20 other markets, each with its OWN position facts, data never used by us before. Practice 2009-2015 (positions exist from 2006), exam 2016-2023.
Two questions, both fixed before the first run:
 A. TRANSPLANT: the rule that did well on oil (real2.json), unchanged, learning on these markets. Real = better than 95 % of 100 copies with the position facts slid to other days, in steadiness 2016-2023, and better than its twin without them.
 B. SCHOOLS: PASSED = the best real pupil makes more money than holding, is steadier than holding and than the 100-day average, beats its twin without positions in money and steadiness (all 2016-2023), and both real pupils beat both fake pupils in steadiness.
python elsewhere.py school PST OUT ID real|fake MINUTES   |   python elsewhere.py exam PST OUT"""
import os; os.environ['TW_PACKS']=',+bets'
import sys,json,glob,time,tempfile; from multiprocessing import get_context; import school as s,endless as e,numpy as np,pandas as pd; from facts import facts; from world import load
B={k:v for k,v in json.load(open(s.H+"/data/bets_all.json")).items() if k!=os.environ.get("TW_WITHOUT")}; GEN=dict(s.GENES)
def make(pst,slide=None):
    sc=e.School(pst,'-',0); sc.M={};sc.f={};sc.X={};sc.yr={};sc.r={};sc.tr={};sc.cap={}; n0=len(sc.meta)
    for k,rows in B.items():
        d=load(pst,k).r; p=(1+d[d.index>='1990']).cumprod(); a,_=e.column(p)
        with tempfile.TemporaryDirectory() as t: json.dump({'own':rows},open(t+'/bets.json','w')); b,m=facts(t,p.index)
        sc.M[k]=p; sc.f[k]=np.hstack([a,b]); sc.yr[k]=p.index.year.to_numpy(); q=p.pct_change(); sc.r[k]=q.fillna(0).to_numpy(float); sc.cap[k]=np.nan_to_num(np.clip((q.rolling(500,min_periods=60).std()/q.rolling(20).std()).to_numpy(float),0,1),nan=1.)
        for n in (100,200): sc.tr[k,n]=(p>p.rolling(n).mean()).to_numpy()
    sc.meta=list(sc.meta)+m; sc.n0=n0; sc.real={k:v.copy() for k,v in sc.f.items()}
    if slide: move(sc,slide)
    return sc
def move(sc,x):
    for k,v in sc.real.items():
        a=v.copy(); on=np.flatnonzero(a[:,sc.n0:].any(1)); a[on,sc.n0:]=np.roll(a[on,sc.n0:],int(x*len(on)),0); sc.f[k]=a
def show(n,m): print(f"  {n:34} ${m['money']:7,.0f} (hold {m['hold']:,.0f}) steady {m['steady']:5.2f} ({m['hold_steady']:.2f}) months {m['months']:.0%} weeks {m['weeks']:.0%} fall {m['fall']:.0%}",flush=True)
if sys.argv[1]=='school':
    _,_,pst,out,sid,kind,mins=sys.argv; rng=np.random.default_rng([5,int(sid),kind=='fake']); x=float(rng.uniform(.15,.85)) if kind=='fake' else None; sc=make(pst,x); tab={k:{str(v):[0,0.] for v in V} for k,V in GEN.items()}; best=[];seen=set();runs=n=0;t0=time.time(); f=f'{out}/{kind}{sid}'
    def save(done): json.dump(dict(kind=kind,slide=x,lessons=n,runs=runs,tab=tab,best=best[:20],done=done),open(f+'.new','w'),default=float); os.replace(f+'.new',f+'.json')
    while time.time()-t0<float(mins)*60:
        g={}; base=best[int(rng.integers(min(len(best),12)))][1] if len(best)>20 and rng.random()<.6 else None
        for k,V in GEN.items():
            if base and rng.random()<.8: g[k]=base[k]; continue
            if rng.random()<.25 or n<40: g[k]=V[int(rng.integers(len(V)))]; continue
            q=np.array([tab[k][str(v)][1]/max(tab[k][str(v)][0],1)+.4*rng.normal()/np.sqrt(tab[k][str(v)][0]+1) for v in V]); g[k]=V[int(q.argmax())]
        key=json.dumps(g)
        if key in seen: continue
        seen.add(key)
        try: o,r=sc.lesson(g); m=e.marks(o,2009,2015)
        except (ValueError,IndexError): continue
        v=s.grade(m,7); runs+=r;n+=1
        for k in GEN: q=tab[k][str(g[k])]; q[0]+=1; q[1]+=v
        if g['packs']: best.append((v,g,m)); best.sort(key=lambda z:-z[0]); del best[40:]
        if n%10==0: save(False)
    save(True)
else:
    pst,out=sys.argv[2:4]; sc=make(pst); go=lambda g,a=2016,b=2023:e.marks(sc.lesson(g,2023)[0],a,b); hun=e.simple(sc,2016,2023); print(len(sc.M),'markets, equal parts, exam 2016-2023'); show('100-day average',hun)
    g0=json.load(open(s.H+'/real2.json'))['best'][0][1]
    def lucky(a): i,g=a; move(sc,.05+.9*i/99); return go(g)
    def luck(g):
        with get_context('fork').Pool(4) as p: return p.map(lucky,[(i,g) for i in range(100)])
    def rate(m,R): return f"beats wrong days: {np.mean([r['steady']<m['steady'] for r in R]):.0%} in steadiness, {np.mean([r['money']<m['money'] for r in R]):.0%} in money (middle ${np.median([r['money'] for r in R]):,.0f}, {np.median([r['steady'] for r in R]):.2f})"
    print('\nA. TRANSPLANT of the oil rule'); m=go(g0); t=go({**g0,'packs':''}); R=luck(g0); show('with own positions',m); show('twin, prices only',t); print('  ',rate(m,R)); print('  A:','REAL' if np.mean([r['steady']<m['steady'] for r in R])>=.95 and m['steady']>t['steady'] else 'not real')
    print('\nB. SCHOOLS'); res={};tot=0
    for f in sorted(glob.glob(out+'/*.json'),reverse=True):
        j=json.load(open(f)); tot+=j['runs']; g=j['best'][0][1]; move(sc,j['slide']) if j['slide'] else move(sc,0); m=go(g); t=go({**g,'packs':''}); n=os.path.basename(f)[:-5]; res[n]=(j['best'][0][0],m,t); print(f"{n}: {j['lessons']:,} lessons, {j['runs']:,} runs {g}"); show('practice 2009-2015',j['best'][0][2]); show('exam with positions',m); show('twin, prices only',t); print('    packs',{k or 'none':(v[0],round(v[1]/max(v[0],1),2)) for k,v in j['tab']['packs'].items()})
        if j['kind']=='real': print('  ',rate(m,luck(g)))
    r=[v for k,v in res.items() if k[0]=='r']; f=[v for k,v in res.items() if k[0]=='f']; _,m,t=max(r,key=lambda v:v[0]); ok=[m['money']>m['hold'],m['steady']>m['hold_steady'],m['steady']>hun['steady'],m['money']>t['money'] and m['steady']>t['steady'],min(v[1]['steady'] for v in r)>max(v[1]['steady'] for v in f)]
    print(f'\nruns: {tot:,}\nB:','PASSED' if all(ok) else 'not passed',dict(zip(('money over holding','steadier than holding','steadier than 100-day','beats twin','real above fake'),map(bool,ok))))
