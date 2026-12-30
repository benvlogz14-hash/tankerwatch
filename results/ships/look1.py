"""First look, 1 December 2021 to 10 July 2022: does the typed depth change in port, and does speed tell loading from unloading? Run: python results/ships/look1.py <folder with 2021/ and 2022/>"""
import sys; F=sys.argv[1]
import pandas as pd,numpy as np,glob
d=pd.concat([pd.read_csv(f) for f in sorted(glob.glob(F+'/2021/*.gz')+glob.glob(F+'/2022/*.gz'))]); d['t']=pd.to_datetime(d.BaseDateTime); d.loc[d.Draft<=0,'Draft']=np.nan
gas=((d.Length>=280)&(d.Width<=55))|((d.Length>=262)&(d.Width<44)); o=d[~gas].sort_values(['MMSI','t'])
# whole stay in US waters (not only port box); port part = still (<1 kn) for 12+ hours
o=o.assign(v=(o.groupby('MMSI').t.diff()>pd.Timedelta(days=5)).astype(int)); o['v']=o.groupby('MMSI').v.cumsum()
R=[]
for (m,v),x in o.groupby(['MMSI','v']):
    s=x.SOG<1
    if s.sum()<12 or x.t.iloc[0]<pd.Timestamp('2021-12-08') or x.t.iloc[-1]>d.t.max()-pd.Timedelta(days=5): continue
    a,b=x.t[s].iloc[0],x.t[s].iloc[-1]; i=x[(x.t<a)&(x.SOG>=8)]; u=x[(x.t>b)&(x.SOG>=8)]
    R.append(dict(m=m,W=x.Width.iloc[-1],L=x.Length.iloc[-1],d0=x.Draft.iloc[:6].median(),d1=x.Draft.iloc[-6:].median(),vi=i.SOG.median(),vo=u.SOG.median(),ni=len(i),no=len(u),lat=x.LAT[s].median(),lon=x.LON[s].median()))
r=pd.DataFrame(R); r['ch']=r.d1-r.d0; r['dv']=r.vo-r.vi; ok=r[(r.ni>=5)&(r.no>=5)]
print(len(r),'stays,',len(ok),'with 5+ hours of steaming before and after')
k=pd.cut(ok.ch,[-20,-2,2,20],labels=['got lighter','no change typed','got deeper'],right=False)
print(ok.groupby(k,observed=True).agg(n=('dv','size'),speed_in=('vi','median'),speed_out=('vo','median'),faster_out=('dv',lambda z:(z>0).mean().round(2))).round(2))
q=ok[ok.ch.abs()>=2]; best=max(((((q.dv<c)==(q.ch>0)).mean(),c) for c in np.arange(-3,3,.1))); print('speed change alone names the direction right:',round(best[0],2),'(cut',round(best[1],1),') always saying the commoner one:',round(max((q.ch>0).mean(),(q.ch<0).mean()),2))
n=ok[ok.ch.abs()<2]; print('no-change stays: typed depth in',n.d0.describe().round(1).to_dict())
print(n.groupby(['W']).size().to_dict())
