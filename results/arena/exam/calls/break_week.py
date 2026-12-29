"""Trying to break 'hold oil, step out for a week on a drop call'. One change at a time. python break_week.py PST outside.json"""
import calls as c,sys,re,io,contextlib,numpy as np
D,_,part,first=c.daily(sys.argv[1],sys.argv[2]); src=open(c.__file__).read()
def go(lab,hz=5,top=200,cost=.0015,data=D,late=0,qn=None,first=first):
    c.TOP=top;c.COST=cost; g=dict(c.__dict__); s=src.split("if __name__=='__main__'")[0]
    if late: s=s.replace('po=1-pd.Series(L.astype(float)).rolling(hz,min_periods=1).mean().shift(2)',f'po=1-pd.Series(L.astype(float)).rolling(hz,min_periods=1).mean().shift({2+late})')
    if qn: s=s.replace('.quantile(.2)',f'.quantile({qn})')
    s=s.replace('COST=.0015; TOP=200;',f'COST={cost}; TOP={top};'); g={'__file__':c.__file__,'__name__':'x'}; exec(s,g); b=io.StringIO()
    with contextlib.redirect_stdout(b): r=g['world'](data,{'w':hz},part,first,talk=True)[0]['w']
    st=re.search(r"stretch: (\{.*\})",b.getvalue()); st=eval(st[1]) if st else {}; print(f"{lab:34} $1,000 -> {1000*r['avoid']:6,.0f} (hold {1000*r['hold']:,.0f}) fall {1-r['fall']:.0%} drop calls right {r['down']:.1%} (any {1-r['base']:.1%}) | US oil 2018-23 {st.get('2018-2023')} 2024-26 {st.get('2024-2026')}",flush=True)
go('as tested')
for t in (25,50,100,400,1000,3000): go(f'{t} rules vote',top=t)
for h in (2,3,4,7,10,15,21): go(f'{h} days ahead',hz=h)
for q in (.1,.3,.4): go(f'most certain {q:.0%} of calls',qn=q)
for x in (0,.003,.005): go(f'fee {x:.2%} a side',cost=x)
for l in (1,2,5): go(f'traded {l} more days late',late=l)
own=lambda n:re.match(r'\d+-step|gap|place|wildness|curve',n)
def keep(f): return {k:(p,[o[i] for i in range(len(n)) if f(n[i])],[m for m in n if f(m)]) for k,(p,o,n) in D.items()}
cal=lambda n:n in 'Mon Tue Wed Thu Fri'.split() or n.startswith('month ')
go('only its own prices',data=keep(own)); go('only outside facts',data=keep(lambda n:not own(n) and not cal(n))); go('without weekday and month',data=keep(lambda n:not cal(n)))
for k in D: go('only '+k,data={k:D[k]})
