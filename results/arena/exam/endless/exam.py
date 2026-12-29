"""The exam, written before any school had finished. Each school sends ONE pupil: its best lesson on the practice years. Also the 20 best together (equal parts).
Passed = at least 60 % in 3 of the 5 marks AND steadier than holding AND steadier than the 100-day average, on BOTH exams; and better than the fake schools' pupils.
python exam.py PST outside.json SCHOOLDIR"""
import endless as e,sys,glob,json,numpy as np,pandas as pd
pst,outp,d=sys.argv[1:4]; show=lambda n,m:print(f"  {n:26}"+' '.join(f'{m[k]:4.0%}' for k in e.KEYS)+f"  steady {m['steady']:5.2f} (hold {m['hold_steady']:.2f})  $1,000 -> {m['money']:7,.0f} (hold {m['hold']:,.0f}) fall {m['fall']:.0%}",flush=True)
real=e.School(pst,outp,0); tot=0; print('marks: months, quarters, years won | years beating holding | calls right')
for who,o in (('oil',False),('others',True)): print('100-day average,',who); show('',e.simple(real,2016 if not o else 1997,2026 if not o else 2023,others=o))
for f in sorted(glob.glob(d+'/*.json'),reverse=True):
    j=json.load(open(f)); tot+=j['runs']; sc=real if j['kind']=='real' else e.School(pst,outp,j['shift']); b=j['best']; print(f"\n{f.split('/')[-1][:-5]}: {j['lessons']:,} lessons, {j['runs']:,} runs. Pupil: {b[0][1]}"); show('practice 1997-2015',b[0][2]); R=[]
    for i,(s,g,m) in enumerate(b[:20]):
        o,_=sc.lesson(g,2026,True); R.append(o)
        if i==0: show('EXAM oil 2016-2026',e.marks({k:o[k] for k in sc.M},2016,2026)); show('EXAM 22 other markets',e.marks({k:o[k] for k in sc.X},1997,2023))
    mix={k:(sum(r[k][0] for r in R)/len(R),np.concatenate([r[k][1] for r in R])) for k in R[0]}; show('20 best, oil',e.marks({k:mix[k] for k in sc.M},2016,2026)); show('20 best, others',e.marks({k:mix[k] for k in sc.X},1997,2023))
    if j['kind']=='real':
        for k,v in j['tab'].items(): print('   ',k,'|',', '.join(f'{a} {x[1]/max(x[0],1):.2f} ({x[0]})' for a,x in sorted(v.items(),key=lambda z:-z[1][1]/max(z[1][0],1))))
print(f'\nruns in all schools: {tot:,}')
