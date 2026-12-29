import sys; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from tankerwatch.research import stocks as K
S='/tmp/claude-0/s/474386326014/scratchpad/'
def g(k):
    d=pd.read_excel(S+f"eia/{k}.xls",sheet_name="Data 1",header=None).iloc[3:,:2].dropna(); return pd.Series(d[1].astype(float).values,pd.to_datetime(d[0]).dt.normalize())
p=pd.read_csv('/home/user/tankerwatch/results/blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0)['Price']; c=pd.DataFrame({'a':g('RCLC1'),'b':g('RCLC2')}).reindex(p.index)
w=pd.read_csv('/home/user/tankerwatch/results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0).sort_index()
d=pd.DataFrame({'price':p/p.iloc[0]*100,'gap':(c.b/c.a.where(c.a>0)-1).clip(-.3,.3)}).join(K.on_days(K.features(w),p.index)).round(5); d['gap']=d.gap.ffill()
cut=[int((d.index<x).sum()) for x in ('2010-01-01','2017-01-01')]; print(len(d),cut)
d.reset_index(drop=True).rename_axis('day').to_csv(S+'vault/all.csv'); d.iloc[:cut[0]].reset_index(drop=True).rename_axis('day').to_csv(S+'arena/train.csv')
