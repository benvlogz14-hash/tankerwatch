"""The endless school. One lesson = one way of building the week-ahead call, tried with every pair of its price facts on four oil markets (200,000 runs or more).
After every lesson the table of what helps is updated and the next lesson is bred from it. Practice = blind years 1997-2015 only.
The exam is opened once, at the end: oil 2016-2026, and markets that never took part (gold, copper, corn, ...), 1997-2023.
Fake schools run the same way on facts slid to other days, but may still pick the real 100-day average and real swings (found by Donald): a hard rival, not pure luck.
python endless.py PST outside.json OUT SCHOOL fake|real MINUTES      TW_ALL=1: round 2, learns from all 26 markets and is graded on weeks won"""
import sys,os,json,time,numpy as np,pandas as pd; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H+'/../calls',H+'/../hundred_million',H+'/../ten_million',H+'/../curve_world']
import calls as c
from world import load
ALL=bool(os.environ.get('TW_ALL')); COST=.0015; WIN=(1,2,3,5,10,21,42,63,100,126,200,252); CUT=(-2,-1.5,-1,-.5,0,.5,1,1.5,2); KIND=('move','gap','place','wild')
GENES=dict(slowest=[21,63,126,252],fastest=[1,3,10,42],kinds=['move gap place wild','move gap wild','gap place','move wild','gap wild','move gap','place wild'],cuts=['all','coarse','middle'],ahead=[3,5,7,10,15,21,42],voters=[25,100,200,500,1500,5000],certain=[.05,.1,.2,.3,.45],
 judge=['proof','size','hit rate'],memory=[1.,.93,.85],use=['hold, out on drop','in only on rise','switch on both'],trend=['none','above 100-day','above 200-day'],size=['full','smaller when wild'],need=[60,200,600])
def column(p):
    l=np.log(p);r=l.diff();s=r.rolling(60,min_periods=30).std();o=[];m=[]
    for k in WIN:
        for kind in KIND:
            if kind=='move': x=l.diff(k)/(s*np.sqrt(k))
            elif k<3: continue
            elif kind=='gap': x=(l-l.rolling(k).mean())/(s*np.sqrt(k))
            elif kind=='place': hi=l.rolling(k).max();lo=l.rolling(k).min(); x=3*(l-lo)/(hi-lo)-1.5
            else:
                if k<5: continue
                x=np.log(r.rolling(k).std()/r.rolling(1000,min_periods=250).std())*2
            x=x.to_numpy(float)
            for q in CUT:
                with np.errstate(invalid='ignore'): o+=[x>q,x<q]
                m+=[(kind,k,q,1),(kind,k,q,0)]
    return np.array(o,np.float32).T,m
class School:
    def __init__(s,pst,outp,shift):
        s.last={}; s.M={k:p for k,(p,_,_) in c.daily(pst,outp)[0].items()}; from world import G; s.X={};s.shift=shift
        for w in ' '.join(G.values()).split():
            if w in ('CRUDE_W','GASOIL','HEATOIL','GASOILINE','BRENT-LAST','ALUMINIUM_LME'): continue
            d=load(pst,w); s.X[w]=(1+d.r[d.index>='1990']).cumprod()
        s.f={}
        for k,p in {**s.M,**s.X}.items(): a,s.meta=column(p); s.f[k]=np.roll(a,int(shift*len(a)),0) if shift else a
        s.yr={k:p.index.year.to_numpy() for k,p in {**s.M,**s.X}.items()}; s.r={k:p.pct_change().fillna(0).to_numpy(float) for k,p in {**s.M,**s.X}.items()}
        s.tr={(k,n):(p>p.rolling(n).mean()).to_numpy() for k,p in {**s.M,**s.X}.items() for n in (100,200)}; s.cap={k:np.nan_to_num(np.clip((p.pct_change().rolling(500,min_periods=60).std()/p.pct_change().rolling(20).std()).to_numpy(float),0,1),nan=1.) for k,p in {**s.M,**s.X}.items()}
    def lesson(s,g,last=2015,others=False):
        ks=g['kinds'].split(); cut={'all':CUT,'coarse':(-1.5,-.5,.5,1.5),'middle':(-1,-.5,0,.5,1)}[g['cuts']]; sel=[i for i,(a,k,q,_) in enumerate(s.meta) if a in ks and g['fastest']<=k<=max(g['slowest'],g['fastest']) and q in cut or a in g.get('packs','').split()]; C=len(sel); hz=g['ahead']; iu=np.triu(np.ones((C,C),bool)); N=np.zeros((C,C),np.float32);A=N.copy();Q=N.copy();P=N.copy(); school=list(s.M)+(list(s.X) if ALL else []); vote=list(s.M)+(list(s.X) if others or ALL else []); V={k:np.full((len(s.yr[k]),2),np.nan) for k in vote}; B={k:s.f[k][:,sel] for k in vote}; F={}
        for k in vote: v=(s.M.get(k) if k in s.M else s.X[k]).to_numpy(float); f=np.full(len(v),np.nan); f[:len(v)-1-hz]=v[1+hz:]/v[1:-hz]-1; F[k]=f
        for y in range(1987,last+1):
            if y>=1997:
                n=np.maximum(N,1e-9); m=A/n
                t=m/np.sqrt(np.maximum(Q/n-m*m,1e-12)/n) if g['judge']=='proof' else m if g['judge']=='size' else (P/n-.5)*np.sqrt(n)
                t[(N<g['need'])|~iu]=0; t=t.ravel(); T=min(g['voters'],len(t)//4); up=np.argpartition(t,-T)[-T:];dn=np.argpartition(t,T)[:T]
                for k in vote:
                    w=s.yr[k]==y
                    if w.any(): b=B[k][w]; V[k][w,0]=(b[:,up//C]*b[:,up%C]).mean(1); V[k][w,1]=(b[:,dn//C]*b[:,dn%C]).mean(1)
            if g['memory']<1: N*=g['memory'];A*=g['memory'];Q*=g['memory'];P*=g['memory']
            for k in school:
                w=np.flatnonzero(s.yr[k]==y); w=w[(w+1+hz<=w.max(initial=0))&~np.isnan(F[k][w])]
                if len(w): b=B[k][w]; f=np.clip(F[k][w],-.2,.2).astype(np.float32)[:,None]; N+=b.T@b;A+=b.T@(b*f);Q+=b.T@(b*f*f);P+=b.T@(b*(f>0))
        out={}
        for k in (vote if others else s.M):
            ok=~np.isnan(V[k][:,0]); x=pd.Series(np.where(ok,V[k][:,0]-V[k][:,1],np.nan)); lo=x.expanding(200).quantile(g['certain']).shift(1).to_numpy();hi=x.expanding(200).quantile(1-g['certain']).shift(1).to_numpy(); x=x.to_numpy(); L=ok&(x<np.minimum(lo,0));U=ok&(x>np.maximum(hi,0))
            s.last[k]=(L,F[k],x)
            if g['use'][0]=='h': w=1-pd.Series(L*1.).rolling(hz,min_periods=1).mean().to_numpy(); hit=(F[k]<0)[L&~np.isnan(F[k])]
            elif g['use'][0]=='i': w=pd.Series(U*1.).rolling(hz,min_periods=1).mean().to_numpy(); hit=(F[k]>0)[U&~np.isnan(F[k])]
            else: w=pd.Series(np.where(L,0.,np.where(U,1.,np.nan))).ffill().fillna(1).to_numpy(); hit=np.concatenate([(F[k]<0)[L&~np.isnan(F[k])],(F[k]>0)[U&~np.isnan(F[k])]])
            if g['trend']!='none': w=w*s.tr[k,int(g['trend'].split()[1].split('-')[0])]
            if g['size']!='full': w=w*s.cap[k]
            pos=np.concatenate([[0,0],w[:-2]]); d=np.abs(np.diff(pos,prepend=0)); idx=(s.M.get(k) if k in s.M else s.X[k]).index; out[k]=(pd.DataFrame({'me':np.log1p(pos*s.r[k])-COST*d,'hold':np.log1p(s.r[k])},idx),hit)
        return out,C*(C+1)//2*len(school)
def marks(out,a,b):
    d=pd.concat([o[0] for o in out.values()],axis=1,keys=out)[str(a):str(b)]; me=np.log(np.exp(d.xs('me',axis=1,level=1)).mean(axis=1)); ho=np.log(np.exp(d.xs('hold',axis=1,level=1)).mean(axis=1)); y,yh=me.groupby(me.index.year).sum(),ho.groupby(ho.index.year).sum(); m=me.groupby([me.index.year,me.index.month]).sum(); q=me.groupby([me.index.year,me.index.quarter]).sum(); hit=np.concatenate([o[1] for o in out.values()]); n=lambda x:float((x>0).mean()); u=me.cumsum()
    wk=n(me.groupby(me.index.to_period('W')).sum()); return dict(weeks=wk,months=n(m),quarters=n(q),years=n(y),beats_hold=float((y>yh).mean()),calls=float(hit.mean()) if len(hit)>50 else 0.,steady=float(me.mean()/(me.std()+1e-9)*252**.5),hold_steady=float(ho.mean()/ho.std()*252**.5),money=float(1000*np.exp(me.sum())),hold=float(1000*np.exp(ho.sum())),fall=float(1-np.exp((u-u.cummax()).min())))
KEYS=('months','quarters','years','beats_hold','calls')
def grade(m):
    if ALL: return 2*(m['steady']-m['hold_steady'])+5*m['weeks']+m['months']      # round 2: weeks won and a smooth ride
    return m['steady']-m['hold_steady']+sum(min(m[k],.65) for k in KEYS)       # profit for the risk first, then the five 60 % marks
def simple(sc,a,b,n=100,others=False):
    o={}
    for k in (sc.X if others else sc.M): w=sc.tr[k,n]*1.; pos=np.concatenate([[0,0],w[:-2]]); o[k]=(pd.DataFrame({'me':np.log1p(pos*sc.r[k])-COST*np.abs(np.diff(pos,prepend=0)),'hold':np.log1p(sc.r[k])},(sc.X if others else sc.M)[k].index),np.zeros(0))
    return marks(o,a,b)
if __name__=='__main__':
    pst,outp,out,sid,kind,mins=sys.argv[1:7]; sid=int(sid); rng=np.random.default_rng([2026,sid,kind=='fake']); sc=School(pst,outp,float(rng.uniform(.15,.85)) if kind=='fake' else 0); tab={k:{str(v):[0,0.] for v in V} for k,V in GENES.items()}; best=[]; runs=0;n=0;t0=time.time();log=[]; seen=set(); f=f'{out}/{kind}{sid}'
    if os.environ.get('TW_FROM'):           # go on from the last round: its table and its best lessons (same kind only)
        import glob
        for q in glob.glob(os.environ['TW_FROM']+f'/{kind}*.json'):
            old=json.load(open(q))
            for k in tab:
                for v,x in old['tab'][k].items(): z=min(1,30/max(x[0],1)); tab[k][v][0]+=x[0]*z; tab[k][v][1]+=x[1]*z
            for _,g,_ in old['best'][:15]:
                if json.dumps(g) not in seen: seen.add(json.dumps(g)); m=marks(sc.lesson(g)[0],1997,2015); best.append((grade(m),g,m))
        best.sort(key=lambda x:-x[0])
    while time.time()-t0<float(mins)*60:
        g={}
        base=best[int(rng.integers(min(len(best),12)))][1] if len(best)>20 and rng.random()<.6 else None
        for k,V in GENES.items():
            if base and rng.random()<.8: g[k]=base[k]; continue
            if rng.random()<.25 or n<60: g[k]=V[int(rng.integers(len(V)))]; continue
            q=np.array([tab[k][str(v)][1]/max(tab[k][str(v)][0],1)+.4*rng.normal()/np.sqrt(tab[k][str(v)][0]+1) for v in V]); g[k]=V[int(q.argmax())]
        key=json.dumps(g)
        if key in seen: continue
        seen.add(key)
        try: o,r=sc.lesson(g); m=marks(o,1997,2015)
        except Exception as e: continue
        s=grade(m); runs+=r;n+=1
        for k in GENES: z=tab[k][str(g[k])]; z[0]+=1; z[1]+=s
        best.append((s,g,m)); best.sort(key=lambda x:-x[0]); best=best[:40]
        if n%25==0: log.append((n,runs,round(best[0][0],3),sum(best[0][2][k]>.6 for k in KEYS))); json.dump(dict(kind=kind,lessons=n,runs=runs,tab=tab,best=best[:20],log=log),open(f+'.new','w'),default=float); os.replace(f+'.new',f+'.json')
    json.dump(dict(kind=kind,lessons=n,runs=runs,tab=tab,best=best[:20],log=log,shift=sc.shift,done=True),open(f+'.new','w'),default=float); os.replace(f+'.new',f+'.json')
