"""Is any condition in ../material.py known too early? Changes the future and looks when a condition first moves. python peek.py"""
import sys,os,tempfile; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))+'/..'); import json,numpy as np,pandas as pd
import material as m
from tankerwatch.research import stocks as K
days=pd.bdate_range('1985-01-01','2026-12-22'); g=np.random.default_rng(3)
real=pd.read_csv(m.ROOT+'/results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0); a=m.weekly(days)
for cut in ('2003-05-16','2014-02-28','2020-04-10'):
    w=real.copy(); k=w.index>=cut; w.loc[k]=w.loc[k]*g.uniform(.5,1.5,w.loc[k].shape); o=pd.read_csv; pd.read_csv=lambda *x,**y:w.copy(); b=m.weekly(days); pd.read_csv=o
    first=min(days[(a[c]!=b[c]).to_numpy()][0] for c in a if (a[c]!=b[c]).any()); print('weekly count of',pd.Timestamp(cut).strftime('%a %d %b %Y'),'first felt on',first.strftime('%a %d %b %Y'))
ix=pd.bdate_range('1990-01-01','2026-12-22'); N=('FRO','TNK','DHT','INSW','XOM','CVX','^GSPC','^VIX','DX-Y.NYB','^TNX','^IRX','HG=F','GC=F'); D={s:dict(date=[str(d.date()) for d in ix],close=(20*np.exp(np.cumsum(g.normal(0,.02,len(ix))))).tolist()) for s in N}; p=tempfile.mkstemp(suffix='.json')[1]
json.dump(D,open(p,'w')); a=m.outside(p,ix); i=6000
for s in N: D[s]['close'][i:]=(np.array(D[s]['close'][i:])*np.exp(np.cumsum(g.normal(0,.05,len(ix)-i)))).tolist()
json.dump(D,open(p,'w')); b=m.outside(p,ix); print('outside prices: earliest change',min(np.flatnonzero((a[c]!=b[c]).to_numpy())[0]-i for c in a),'days after the first changed price')
