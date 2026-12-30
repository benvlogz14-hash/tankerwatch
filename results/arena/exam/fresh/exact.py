"""Diary of EXACTLY the rule in the app (calls/freeze.py), blind 1997-2026: every time it stepped out, what that saved or cost, and what is left of its lead without the crashes. The other diary (diary.py) is of a stricter cousin.
python exact.py PST outside.json FRESH"""
import sys,os,re; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H,H+'/../calls']; import calls as c,numpy as np,pandas as pd
from facts import facts
D,_,part,first=c.daily(sys.argv[1],sys.argv[2]); own=re.compile(r'\d+-step move|gap to|place in|wildness now'); D={k:(p,[o[i] for i in range(len(n)) if own.match(n[i])],[m for m in n if own.match(m)]) for k,(p,o,n) in D.items()}
s=open(c.__file__).read().split("if __name__=='__main__'")[0]; assert s.count("avoid.append(g_.sum());")==1; s=s.replace("avoid.append(g_.sum());","avoid.append(g_.sum()); KEEP[k]=pd.DataFrame({'pos':po,'me':np.log1p(po*r)-COST*do,'hold':np.log1p(np.nan_to_num(r))},p.index)[i:];"); g={'__file__':c.__file__,'__name__':'x','KEEP':{}}; exec(s,g); g['world'](D,{'week':5},part,first); K=g['KEEP']; me=pd.concat([v.me for v in K.values()],axis=1,keys=K).fillna(0); ho=pd.concat([v.hold for v in K.values()],axis=1,keys=K).fillna(0)
av=pd.concat([(lambda w,r:np.log1p(w*r)-.0015*w.diff().abs().fillna(0))((p>p.rolling(100).mean()).astype(float).shift(2).fillna(0),p.pct_change().fillna(0)) for p,_,_ in D.values()],axis=1,keys=D).reindex(me.index).fillna(0)
m=lambda x:1000*np.exp(x.sum().mean()); cuts=[('as it is',[]),('without 2008-09',[('2008-07','2009-06')]),('without 2014-16',[('2014-10','2016-06')]),('without 2020',[('2020-01','2020-12')]),('without all three',[('2008-07','2009-06'),('2014-10','2016-06'),('2020-01','2020-12')])]
print('money, blind 1997-2026, the crash years taken out of every column')
for n,q in cuts:
    z=np.ones(len(me),bool)
    for a,b in q: z&=~((me.index>=a)&(me.index<=pd.Timestamp(b)+pd.offsets.MonthEnd(0)))
    print(f'  {n:20} call ${m(me[z]):8,.0f} | holding ${m(ho[z]):8,.0f} | 100-day average ${m(av[z]):8,.0f}')
y=(me-ho).mean(axis=1).groupby(me.index.year).sum(); print('gain on holding, per year:',' '.join(f'{a}:{np.expm1(b):+.0%}' for a,b in y.items())); print(f'ahead in {np.mean(y>.005):.0%} of years, behind in {np.mean(y<-.005):.0%}; best three years {np.expm1(y.nlargest(3).sum()):+.0%}, all others together {np.expm1(y.sum()-y.nlargest(3).sum()):+.0%}')
rng=np.random.default_rng(1); b=np.array([rng.choice(y,len(y)).sum() for _ in range(20000)]); print(f'luck of the years: lead anywhere from {np.exp(np.quantile(b,.025)):.2f} to {np.exp(np.quantile(b,.975)):.2f} times holding; behind holding in {np.mean(b<0):.0%} of the draws')
rows=[]
for k,v in K.items():
    out=(v.pos<.999).to_numpy(); e=np.flatnonzero(np.diff(np.concatenate([[0],out,[0]]))); ex=(v.me-v.hold).to_numpy(); a,mm=facts(sys.argv[3],v.index); p=D[k][0].reindex(v.index); l=np.log(p); vol=l.diff().rolling(20).std()/l.diff().rolling(500).std(); con={'under 100-day average':p<p.rolling(100).mean(),'under 200-day average':p<p.rolling(200).mean(),'fell over the last month':l.diff(21)<0,'fell over the last year':l.diff(252)<0,'wild':vol>1.2,'calm':vol<.85,'winter half':pd.Series(v.index.month.isin([10,11,12,1,2,3]),v.index)}
    con={**{n:x.to_numpy() for n,x in con.items()},**{f"{q[0][1:]}: {q[1]} {'above' if q[3] else 'below'} usual":x>0 for q,x in zip(mm,a.T) if q[2]==0}}
    for i,j in zip(e[::2],e[1::2]): t=max(i-2,0); rows.append(dict(market=k,out_from=v.index[i].date(),back=v.index[min(j,len(v)-1)].date(),days=j-i,oil=np.expm1(v.hold.iloc[i:j].sum()),saved=1000*np.expm1(ex[i:min(j+1,len(ex))].sum()),**{n:bool(x[t]) for n,x in con.items()}))
R=pd.DataFrame(rows); R['right']=R.saved>0; R.assign(oil=(100*R.oil).round(1),saved=R.saved.round(1))[['market','out_from','back','days','oil','saved','right']].to_csv(H+'/exact.csv',index=False)
f=lambda x:f"{len(x)} times out, right {x.right.mean():.0%}, average {x.saved.mean():+.1f} per $1,000 (right {x.saved[x.right].mean():+.0f}, wrong {x.saved[~x.right].mean():+.0f})"
print('\nevery time it stepped out:',f(R))
for a,b in ((0,5),(6,10),(11,30),(31,999)): x=R[(R.days>=a)&(R.days<=b)]; print(f'  out for {a}-{b} days: {f(x)}, together {x.saved.sum():+,.0f}')
Y=pd.to_datetime(R.out_from).dt.year; mid=int(Y.median()); T=[]
for n in R.columns[6:-1]:
    d=[(R[z&R[n]],R[z&~R[n]]) for z in (Y<mid,Y>=mid)]
    if min(len(q) for u in d for q in u)>=20: T.append((n,*[w for a,b in d for w in (len(a),a.right.mean(),a.saved.mean()-b.saved.mean())]))
T=pd.DataFrame(T,columns=['when','n1','right1','extra1','n2','right2','extra2']); print(f'\nwhat separates right from wrong? split at {mid}, {len(T)} circumstances'); print(T[~T.when.str.contains(':')].round(2).to_string(index=False)); t=T.reindex(T.extra1.abs().sort_values(ascending=False).index).head(20); print('\nbest 20 of the first half'); print(t.round(2).to_string(index=False)); print(f'same sign later: {np.mean(np.sign(t.extra1)==np.sign(t.extra2)):.0%} of the 20, {np.mean(np.sign(T.extra1)==np.sign(T.extra2)):.0%} of all; link {T.extra1.corr(T.extra2):+.2f}')
