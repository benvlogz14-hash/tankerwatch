"""Fixed before the first run. Pupil = each school's best lesson that uses new data. PASSED = a real pupil makes more money than holding AND is steadier than holding AND beats the 100-day average,
in BOTH halves (oil 2016-2020 and 2021-2026), AND beats its own twin without the new data over 2016-2026, AND beats every fake pupil on steadiness. These years were opened before (rounds 1-3), so a pass earns a live test, nothing more.
python exam.py PST outside.json FRESH SCHOOLDIR"""
import school as s,endless as e,sys,glob,json
pst,outp,fr,d=sys.argv[1:5]; real=s.make(pst,outp,fr,0); tot=0; P=[('practice 97-15',1997,2015),('2016-2020',2016,2020),('2021-2026',2021,2026),('2016-2026',2016,2026)]; res={}
def show(n,ms): print(f'  {n:22}'+' | '.join(f"{l}: ${m['money']:,.0f} (hold {m['hold']:,.0f}) steady {m['steady']:.2f} ({m['hold_steady']:.2f}) months {m['months']:.0%} weeks {m['weeks']:.0%} fall {m['fall']:.0%}" for (l,_,_),m in zip(P,ms)),flush=True)
A=[e.simple(real,a,b) for _,a,b in P]; show('100-day average',A)
for f in sorted(glob.glob(d+'/*.json'),reverse=True):
    j=json.load(open(f)); tot+=j['runs']; sc=real if j['kind']=='real' else s.make(pst,outp,fr,j['shift']); g=j['best'][0][1]; n=f.split('/')[-1][:-5]; print(f"\n{n}: {j['lessons']:,} lessons, {j['runs']:,} runs, {j['new']} new facts. {g}")
    o=sc.lesson(g,2026)[0]; m=[e.marks(o,a,b) for _,a,b in P]; o=sc.lesson({**g,'packs':''},2026)[0]; t=[e.marks(o,a,b) for _,a,b in P]; show('with new data',m); show('twin, prices only',t); res[n]=(m,t)
    if j['plain']: o=sc.lesson(j['plain'][0][1],2026)[0]; show('best prices only',[e.marks(o,a,b) for _,a,b in P])
    for k in ('packs','use','trend','size','judge','ahead'): print('   ',k,'|',', '.join(f'{a or "none"} {x[1]/max(x[0],1):+.2f} ({x[0]})' for a,x in sorted(j['tab'][k].items(),key=lambda q:-q[1][1]/max(q[1][0],1))))
fk=max([r[0][3]['steady'] for n,r in res.items() if n[0]=='f'],default=-9); print(f'\nruns: {tot:,}')
for n,(m,t) in res.items():
    if n[0]=='r': print(n,'PASSED' if all(m[i]['money']>m[i]['hold'] and m[i]['steady']>m[i]['hold_steady'] and m[i]['steady']>A[i]['steady'] for i in (1,2)) and m[3]['steady']>t[3]['steady'] and m[3]['money']>t[3]['money'] and m[3]['steady']>fk else 'not passed')
