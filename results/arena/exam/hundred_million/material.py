"""New material as yes/no conditions, each known at the close of its day. Every one also in reverse, so the runs decide which way is right."""
import sys,os,json,numpy as np,pandas as pd; H=os.path.dirname(os.path.abspath(__file__)); ROOT=H+'/../../../..'; sys.path[:0]=[H+'/../ten_million',ROOT]
from tankerwatch.research.stocks import features,on_days
def weekly(days):
    f=on_days(features(pd.read_csv(ROOT+'/results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0)),days); keep=[c for c in f.columns if c.split(':')[0] in ('crude_stock','gasoline_stock','diesel_stock','refining','imports','use','cushing_stock')]
    return {f'{c} {w}':((f[c]>0) if w=='high' else (f[c]<0)) for c in keep for w in ('high','low')}
def outside(path,days):
    D=json.load(open(path)); P={k:pd.Series(v['close'],pd.to_datetime(v['date'])) for k,v in D.items()}; o={}
    def add(n,x):                              # x>0 or x<0, last known value, at most a week old
        x=x.dropna().reindex(days,method='ffill',tolerance=pd.Timedelta(days=7)); o[n+' up']=x>0; o[n+' down']=x<0
    up=lambda p,n:np.log(p/p.shift(n)); tank=pd.concat([up(P[s],1) for s in ('FRO','TNK','DHT','INSW')],axis=1).mean(axis=1).cumsum(); sh=pd.concat([up(P[s],1) for s in ('XOM','CVX')],axis=1).mean(axis=1).cumsum(); sp=np.log(P['^GSPC'])
    add('stock market 3 months',up(P['^GSPC'],63)); add('fear index against its year',np.log(P['^VIX']/P['^VIX'].rolling(250).mean())); add('dollar 3 months',up(P['DX-Y.NYB'],63)); add('dollar 1 year',up(P['DX-Y.NYB'],252))
    add('10-year rate 3 months',P['^TNX'].diff(63)); add('long minus short rate',P['^TNX']-P['^IRX']); add('oil shares 1 month',sh.diff(21)); add('oil shares against stocks 3 months',(sh-sp.reindex(sh.index)).diff(63)); add('copper 3 months',up(P['HG=F'],63)); add('gold 3 months',up(P['GC=F'],63))
    add('tanker shares 1 month',tank.diff(21)); add('tanker shares 3 months',tank.diff(63)); add('tanker shares against oil shares 3 months',(tank-sh.reindex(tank.index)).diff(63)); return o
