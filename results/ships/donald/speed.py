"""Ryan's idea: does speed tell a full tanker from an empty one? Practice year 2022.   python results/ships/donald/speed.py
Only ships whose typed depth really changes, only open water (deep Gulf, Atlantic, Pacific), 8 to 18 knots, 12 hours or more per crossing."""
import sys; from pathlib import Path; sys.path.insert(0,str(Path(__file__).parent.parent))
import numpy as np, pandas as pd
from berths import load
d=load(); d['kind']=np.select([d.Width>=56,d.Width>=46],['VLCC','Suezmax'],'Aframax')
# honest ships: depth changes by 2 m or more at least twice in the year
v=d.groupby('MMSI').Draft.agg(lambda x:(x.dropna().diff().abs()>=2).sum()); honest=v[v>=2].index; print('ships',d.MMSI.nunique(),'that change depth twice or more',len(honest),'never',(v==0).sum())
la,lo=d.LAT,d.LON; deep=((la<27)&(lo<-83)&(lo>-96.3))|((lo>-80)&(la<37)&(lo>-79.5))|((lo<-125))
s=d[d.MMSI.isin(honest)&(d.SOG.between(8,18))&deep].copy()
lo_=s.groupby('MMSI').Draft.transform(lambda x:x.quantile(.05)); hi=s.groupby('MMSI').Draft.transform(lambda x:x.quantile(.95)); s=s[(hi-lo_)>=4]; r=((s.Draft-lo_)/(hi-lo_)).loc[s.index]; s['state']=np.where(r>.75,'full',np.where(r<.25,'empty','')) ; s=s[s.state!='']
g=s.groupby(['kind','MMSI','state']).SOG.agg(['mean','size']).unstack(); ok=(g['size']>=24).all(axis=1); m=g['mean'][ok]; diff=m['empty']-m['full']
print(pd.DataFrame(dict(ships=ok[ok].groupby('kind').size(),full=m.full.groupby('kind').mean(),empty=m['empty'].groupby('kind').mean(),difference=diff.groupby('kind').mean(),empty_faster=(diff>0).groupby('kind').mean())).round(2).to_string())
# one voyage: can the mean speed of one crossing name the state?
s=s.sort_values(['MMSI','t']); s['leg']=((s.groupby('MMSI').t.diff()>pd.Timedelta('3D'))|(s.state!=s.groupby('MMSI').state.shift())).cumsum()
l=s.groupby('leg').agg(ship=('MMSI','first'),kind=('kind','first'),state=('state','first'),v=('SOG','mean'),n=('SOG','size')); l=l[l.n>=12]
own=l.groupby('ship').v.transform('mean'); cnt=l.groupby('ship').v.transform('size'); l['own']=(own*cnt-l.v)/(cnt-1); q=l[cnt>1]
y=(q.state=='empty'); print(len(l),'crossings of 12+ hours;',f'empty {np.mean(l.state=="empty"):.0%}'); 
from itertools import product
def auc(x,y): a,b=x[y],x[~y]; return np.mean([(a.to_numpy()[:,None]>b.to_numpy()[None]).mean()])
print('chance to tell empty from full by one crossing (0.5 = nothing, 1 = always): plain speed %.2f, against the same ship\'s other crossings %.2f'%(auc(l.v,l.state=='empty'),auc(q.v-q.own,y)))
print('\nthe same crossings, split by coming (a stop follows within 3 days) and going (a stop came before)')
st=d[d.SOG<.7].groupby('MMSI').t.apply(lambda x:x.to_numpy()).to_dict(); e=s.groupby('leg').t.agg(['min','max']).loc[l.index]
def way(ship,a,b):
    x=st.get(ship); 
    if x is None: return ''
    i=np.searchsorted(x,np.datetime64(b)); j=np.searchsorted(x,np.datetime64(a))-1
    f=(x[i]-np.datetime64(b))/np.timedelta64(1,'h') if i<len(x) else 1e9; p=(np.datetime64(a)-x[j])/np.timedelta64(1,'h') if j>=0 else 1e9
    return 'coming' if f<72 and f<p else 'going' if p<72 else ''
l['way']=[way(q.ship,a,b) for q,a,b in zip(l.itertuples(),e['min'],e['max'])]
print(l[l.way!=''].groupby(['kind','way','state']).v.agg(['mean','median','size']).round(2).to_string())
for w in ('coming','going'):
    q=l[l.way==w]; print(w,'tell empty from full: %.2f'%auc(q.v,q.state=='empty'), len(q))
print('tell coming from going: %.2f'%auc(l[l.way!=''].v,l[l.way!=''].way=='going'))
