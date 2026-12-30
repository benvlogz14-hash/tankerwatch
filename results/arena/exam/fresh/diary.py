"""Every blind drop call of the week-ahead rule on US oil, gas oil, heating oil and gasoline since 1997: right or wrong, what it saved or cost against holding, and what was going on.
Then: how much hangs on a few crashes, and which circumstances separate right from wrong in the first half of the cases, and do they still in the second? python diary.py PST outside.json FRESH"""
import school as s,endless as e,sys,numpy as np,pandas as pd; from facts import facts
g=dict(slowest=252,fastest=1,kinds='move gap place wild',cuts='middle',ahead=5,voters=200,certain=.2,judge='proof',memory=1.,use='hold, out on drop',trend='none',size='full',need=60)
sc=e.School(sys.argv[1],sys.argv[2],0); o,_=sc.lesson(g,2026); rows=[]; miss=[]; print('markets',list(sc.M))
for k in list(sc.M):
    p=sc.M[k]; L,F,x=sc.last[k]; d=o[k][0]; extra=(d.me-d.hold).to_numpy(); l=np.log(p); ix=p.index; vol=(l.diff().rolling(20).std()/l.diff().rolling(500).std()).to_numpy(); on=np.flatnonzero(L); a,m=facts(sys.argv[3],ix)
    con={'below its 100-day average':(p<p.rolling(100).mean()),'below its 200-day average':(p<p.rolling(200).mean()),'fell over the last month':l.diff(21)<0,'fell over the last year':l.diff(252)<0,'near its 3-month low':(p<=p.rolling(63).min()*1.03),'wild (more than usual)':pd.Series(vol>1.3,ix),'calm':pd.Series(vol<.8,ix),'winter half (Oct-Mar)':pd.Series(ix.month.isin([10,11,12,1,2,3]),ix),'just fell over 8% in a week':l.diff(5)<-.08}
    for (pack,n,q,over),c in zip(m,a.T):
        if q==0 and pack!='+ports': con[f"{pack[1:]}: {n} {'above' if over else 'below'} usual"]=pd.Series(c>0,ix)
    eps=np.split(on,np.flatnonzero(np.diff(on)>8)+1)                      # calls within 8 days of each other are one spell
    for q in eps:
        a0,b0=q[0],min(q[-1]+7,len(p)-1); b1=min(q[-1]+6,len(p)-1); r=p.iloc[b1]/p.iloc[min(a0+1,len(p)-1)]-1; rows.append(dict(market=k,start=ix[a0].date(),end=ix[b1].date(),calls=len(q),oil=r,saved=1000*np.expm1(extra[a0:b0+1].sum()),**{n:bool(c.iloc[a0]) for n,c in con.items()}))
    w=(l.shift(-5)-l).iloc[::5]; w=w['1997':].nsmallest(40)
    for t in w.index: i=ix.get_loc(t); miss.append((k,t.date(),float(np.expm1(w[t])),bool(L[max(0,i-5):i].any())))
D=pd.DataFrame(rows); C=list(D.columns[6:]); D['right']=D.saved>0; D.iloc[:,:6].assign(right=D.right,saved=D.saved.round(1),oil=(100*D.oil).round(1)).to_csv(s.H+'/diary.csv',index=False)
f=lambda x:f"{len(x)} spells, right {x.right.mean():.0%}, saved ${x.saved.sum():+,.0f} (right ones ${x.saved[x.right].mean():+.0f} each, wrong ones ${x.saved[~x.right].mean():+.0f})"
print('all:',f(D)); y=pd.to_datetime(D.start).dt.year; mid=int(y.median()); print('cases split at',mid); print('first half:',f(D[y<mid])); print('second half:',f(D[y>=mid]))
for k in D.market.unique(): print(k,f(D[D.market==k]))
top=D.sort_values('saved'); 
print('\nwithout the crashes (same rule, but holding through them):')
for lab,cut in (('as it is',[]),('without 2020',[('2020-01-01','2020-12-31')]),('without 2020 and 2014-16',[('2020-01-01','2020-12-31'),('2014-10-01','2016-06-30')]),('also without 2008-09',[('2020-01-01','2020-12-31'),('2014-10-01','2016-06-30'),('2008-07-01','2009-06-30')])):
    a=pd.concat([v[0]['me'] for v in o.values()],axis=1)['1997':]; h=pd.concat([v[0]['hold'] for v in o.values()],axis=1)['1997':]
    for u,v in cut: a.loc[u:v]=h.loc[u:v].to_numpy()
    t=lambda q:1000*np.exp(np.log(np.exp(q).mean(axis=1)).sum()); print(f'  {lab:28} $1,000 -> {t(a):,.0f} (holding {t(h):,.0f})')
E=(pd.concat([v[0]['me'] for v in o.values()],axis=1).mean(axis=1)-pd.concat([v[0]['hold'] for v in o.values()],axis=1).mean(axis=1))['1997':].groupby(lambda t:t.year).sum(); print('gain on holding per year:',{int(a):f'{np.expm1(b):+.0%}' for a,b in E.items() if abs(b)>.005}); print('\nthe 5 worst and the 5 best spells carry',f"${top.saved.head(5).sum():+,.0f} and ${top.saved.tail(5).sum():+,.0f}"); print(pd.concat([top.head(8),top.tail(8)])[['market','start','end','calls','oil','saved']].round(2).to_string(index=False))
R=[]
for c in C:
    a,b=D[(y<mid)&D[c]],D[(y>=mid)&D[c]]; a_,b_=D[(y<mid)&~D[c]],D[(y>=mid)&~D[c]]
    if min(len(a),len(b),len(a_),len(b_))>=8: R.append((c,len(a),a.right.mean(),a.saved.mean()-a_.saved.mean(),len(b),b.right.mean(),b.saved.mean()-b_.saved.mean()))
R=pd.DataFrame(R,columns=['circumstance','n early','right early','extra $ early','n late','right late','extra $ late']); print('\ncircumstances with enough cases:',len(R)); own=[c for c in C if ':' not in c]
print('\nprice circumstances'); print(R[R.circumstance.isin(own)].round(2).to_string(index=False)); t=R.reindex(R['extra $ early'].abs().sort_values(ascending=False).index).head(20); print('\nthe 20 that separated best in the first half, and in the second'); print(t.round(2).to_string(index=False))
print(f"kept the same sign later: {(np.sign(t['extra $ early'])==np.sign(t['extra $ late'])).mean():.0%} of these 20, {(np.sign(R['extra $ early'])==np.sign(R['extra $ late'])).mean():.0%} of all, link between early and late {R['extra $ early'].corr(R['extra $ late']):+.2f}")
M=pd.DataFrame(miss,columns=['market','week from','oil','warned']); print('\nthe 40 worst weeks per market: warned in the week before',f"{M.warned.mean():.0%}; share of all weeks with a call {np.mean([sc.last[k][0][sc.yr[k]>=1997].mean() for k in list(sc.M)]):.0%} of days"); print(M.sort_values('oil').head(12).to_string(index=False))
