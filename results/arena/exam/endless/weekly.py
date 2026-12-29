"""What a day, a week, a month feels like with $1,000 in the week-ahead call (prices only, blind), beside holding and the 100-day average. python weekly.py PST outside.json"""
import endless as e,sys,numpy as np,pandas as pd
sc=e.School(sys.argv[1],sys.argv[2],0); g=dict(slowest=252,fastest=1,kinds='move gap place wild',cuts='middle',ahead=5,voters=200,certain=.2,judge='proof',memory=1.,use='hold, out on drop',trend='none',size='full',need=60)
o,_=sc.lesson(g,2026); a=pd.concat([v[0]['me'] for v in o.values()],axis=1); h=pd.concat([v[0]['hold'] for v in o.values()],axis=1); f=lambda d:np.log(np.exp(d).mean(axis=1))
t=[]
for k in sc.M: w=sc.tr[k,100]*1.; pos=np.concatenate([[0,0],w[:-2]]); t.append(pd.Series(np.log1p(pos*sc.r[k])-e.COST*np.abs(np.diff(pos,prepend=0)),sc.M[k].index))
for lab,a0,b0 in (('1997-2026','1997','2026'),('last ten years','2017','2026'),('2026','2026','2026')):
    print('\n'+lab)
    for n,s in (('week-ahead call',f(a)),('100-day average',f(pd.concat(t,axis=1))),('just holding',f(h))):
        s=s[a0:b0]; r=[]
        for q in ('D','W','ME','YE'):
            x=np.expm1(s.resample(q).sum()) if q!='D' else np.expm1(s); r.append(f"{(x>0).mean():.0%} up, average {1000*x.mean():+.2f}, worst {1000*x.min():+.0f}")
        print(f'  {n:16} day: {r[0]} | week: {r[1]} | month: {r[2]} | year: {r[3]}')
