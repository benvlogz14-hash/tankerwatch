"""Round 4: does NEW data help? Same breeding as the endless school, plus packs of new facts (facts.py). Prices are always real, also in the fake schools: there ONLY the new facts are slid to other days.
So a real school can beat a fake one only through the new data. Practice = blind 1997-2015, graded on money and steadiness against holding, no 60 % marks.
python school.py PST outside.json FRESH OUT SCHOOL real|fake MINUTES"""
import sys,os,json,time; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H,H+'/../endless']
import endless as e,numpy as np
from facts import facts
PACKS=['','+world','+countries','+bets','+world +countries','+world +bets','+countries +bets','+world +countries +bets']          # ports start in 2019, after the practice years: tested apart in ports.py
PACKS=os.environ['TW_PACKS'].split(',') if 'TW_PACKS' in os.environ else PACKS        # e.g. TW_PACKS=,+bets : only prices and CFTC positions
GENES={**e.GENES,'packs':PACKS,'cuts':['coarse','middle'],'fastest':[3,10,42],'voters':[100,200,500,1500,5000]}
def slide(a,meta,shift):
    """Slide the new facts to other days, each pack only inside the days that have it. Sliding everything also moves the empty early years into the exam years, and a fake pupil without data is no rival. TW_OLD_SLIDE=1: as in round 4."""
    if os.environ.get('TW_OLD_SLIDE'): return np.roll(a,int(shift*len(a)),0)
    a=a.copy()
    for k in dict.fromkeys(m[0] for m in meta):
        own=[i for i,m in enumerate(meta) if m[0]==k]; on=np.flatnonzero(a[:,own].any(1)); a[np.ix_(on,own)]=np.roll(a[np.ix_(on,own)],int(shift*len(on)),0)
    return a
def make(pst,outp,fresh,shift):
    sc=e.School(pst,outp,0); n0=len(sc.meta)
    for k,p in sc.M.items(): a,m=facts(fresh,p.index); a=slide(a,m,shift) if shift else a; sc.f[k]=np.hstack([sc.f[k],a])
    sc.meta=list(sc.meta)+m; sc.X={}; sc.shift=shift; sc.new=len(m); return sc
def grade(m,years): return m['steady']-m['hold_steady']+10*np.log(m['money']/m['hold'])/years
if __name__=='__main__':
    pst,outp,fresh,out,sid,kind,mins=sys.argv[1:8]; rng=np.random.default_rng([4,int(sid),kind=='fake']); sc=make(pst,outp,fresh,float(rng.uniform(.15,.85)) if kind=='fake' else 0); tab={k:{str(v):[0,0.] for v in V} for k,V in GENES.items()}; best=[];seen=set();runs=n=0;t0=time.time(); f=f'{out}/{kind}{sid}'
    def save(done): json.dump(dict(kind=kind,shift=sc.shift,lessons=n,runs=runs,new=sc.new,tab=tab,best=best[:20],plain=plain[:20],done=done),open(f+'.new','w'),default=float); os.replace(f+'.new',f+'.json')
    plain=[]
    while time.time()-t0<float(mins)*60:
        g={}; base=best[int(rng.integers(min(len(best),12)))][1] if len(best)>20 and rng.random()<.6 else None
        for k,V in GENES.items():
            if base and rng.random()<.8: g[k]=base[k]; continue
            if rng.random()<.25 or n<60: g[k]=V[int(rng.integers(len(V)))]; continue
            q=np.array([tab[k][str(v)][1]/max(tab[k][str(v)][0],1)+.4*rng.normal()/np.sqrt(tab[k][str(v)][0]+1) for v in V]); g[k]=V[int(q.argmax())]
        key=json.dumps(g)
        if key in seen: continue
        seen.add(key)
        try: o,r=sc.lesson(g); m=e.marks(o,1997,2015)
        except (ValueError,IndexError): continue
        s=grade(m,19); runs+=r;n+=1
        for k in GENES: q=tab[k][str(g[k])]; q[0]+=1; q[1]+=s
        L=best if g['packs'] else plain; L.append((s,g,m)); L.sort(key=lambda x:-x[0]); del L[40:]
        if n%10==0: save(False)
    save(True)
