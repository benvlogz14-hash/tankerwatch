"""Hormuz 2026 day by day, and a simple alarm: tankers at half of normal or less -> hold oil until they are back. For each delay in the ship data."""
import os,sys,json,numpy as np,pandas as pd
c=pd.read_csv(os.environ['TW_WEB']+'/choke.csv',parse_dates=['date']); D=json.load(open(sys.argv[1])); px=pd.DataFrame({k:pd.Series(D[k]['close'],pd.to_datetime(D[k]['date'])) for k in ('USO','BNO')}); t=c.pivot_table(index='date',columns='portname',values='n_tanker'); h=t['Strait of Hormuz']
print(pd.concat([h['2026-02-20':'2026-03-20'],px.USO.reindex(h['2026-02-20':'2026-03-20'].index).round(1),px.BNO.reindex(h['2026-02-20':'2026-03-20'].index).round(1)],axis=1).T.to_string())
print('\nmonth ends USO',px.USO['2025-12':].resample('ME').last().round(0).astype(int).tolist(),'\n              BNO',px.BNO['2025-12':].resample('ME').last().round(0).astype(int).tolist())
def alarm(s,lag,avg=3,low=.5):
    n=s.rolling(365,min_periods=180).median().shift(30); x=(s.rolling(avg).mean()/n); x.index=x.index+pd.Timedelta(days=lag); return (x<low)
r=px.pct_change()['2019-07':].fillna(0); hold=1000*(1+r).prod()
print('\nalarm: 3-day average at half of the normal of the past year, trade at the next close, 0.15 % a side. $1,000, July 2019 to now. holding:',hold.round(0).astype(int).to_dict())
for k in ('Strait of Hormuz','Bab el-Mandeb Strait','Suez Canal','Bosporus Strait'):
    for lag in (0,1,3,7,14):
        w=alarm(t[k],lag).reindex(r.index,method='ffill').fillna(False).astype(float).shift(2 if lag==0 else 1,fill_value=0).shift(1,fill_value=0) if lag else alarm(t[k],0).reindex(r.index,method='ffill').fillna(False).astype(float).shift(2,fill_value=0)
        g=r.mul(w,axis=0)-.0015*w.diff().abs().fillna(0).to_numpy()[:,None]; first=w.index[(w.diff()==1)]; print(f"  {k:22} data {lag:2} days late: USO ${1000*(1+g.USO).prod():,.0f} BNO ${1000*(1+g.BNO).prod():,.0f}, in oil {w.mean():.0%} of days, alarms {len(first)}: {[str(x.date()) for x in first][:8]}")
