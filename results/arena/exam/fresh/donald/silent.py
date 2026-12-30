"""Why did all four round-5 pupils on oil sit out nearly all of 2016-2026? Share of days invested, and on how many days they said "out" or "in".
python donald/silent.py PST FRESH SCHOOLS   (from results/arena/exam/fresh, TW_PACKS=,+bets)"""
import sys,glob,json; sys.path.insert(0,'.')
import school as s,numpy as np,pandas as pd
sc=s.make(sys.argv[1],'-',sys.argv[2],0)
for f in sorted(glob.glob(sys.argv[3]+'/*.json')):
    g=json.load(open(f))['best'][0][1]
    for name,h in (('with positions',g),('prices only',dict(g,packs=''))):
        o,_=sc.lesson(h,2026); inv={};sig={}
        for k,(d,_) in o.items():
            inv[k]=(d.me!=0)[d.hold!=0]; L,F,x=sc.last[k]; up=x>np.maximum(pd.Series(x).expanding(200).quantile(1-g['certain']).shift(1).to_numpy(),0); sig[k]=pd.DataFrame({'out':L,'in':up},d.index)*1.
        a,b=pd.concat(inv,axis=1).mean(axis=1),sum(sig.values())/len(sig)
        print(f"{f.split('/')[-1][:-5]:7}{name:15}",' | '.join(f"{p}-{q}: invested {a[str(p):str(q)].mean():.0%}, says out {b['out'][str(p):str(q)].mean():.0%}, in {b['in'][str(p):str(q)].mean():.0%}" for p,q in ((1997,2005),(2006,2015),(2016,2020),(2021,2026))),flush=True)
