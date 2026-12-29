"""A ship alarm nobody can have fitted to March 2026: it rings when a strait falls below EVERYTHING seen in earlier years. There is nothing to choose.
Quiet = average tankers of the last N days / the normal (median) of the year before that. The line for a year is the lowest value of all earlier years; 2019-2020 only
sets the first line, so 2021-2025 shows the false alarms blind, and 2026 is the exam. One alarm lasts until the strait is back above half of normal for a week.
All 28 straits with 5 or more tankers a day, N = 1, 3 and 7, all printed. Then: had the oil price itself already rung (new 55-day high)?
TW_WEB=<folder with choke.csv> python alarm.py outside.json"""
import os,sys,json,numpy as np,pandas as pd
c=pd.read_csv(os.environ['TW_WEB']+'/choke.csv',parse_dates=['date']); t=c.pivot_table(index='date',columns='portname',values='n_tanker').asfreq('D'); P=json.load(open(sys.argv[1])); px=pd.DataFrame({k:pd.Series(P[k]['close'],pd.to_datetime(P[k]['date'])) for k in ('USO','BNO')}); r=(1+px.pct_change().mean(axis=1).fillna(0)).cumprod(); up=(px>px.rolling(55).max().shift(1)).any(axis=1)
def after(d,n):                                  # bought at the first close after the day d is over
    i=r.index.searchsorted(d,side='right'); return r.iloc[i+n]/r.iloc[i]-1 if i+n<len(r) else np.nan
base=(r.shift(-20)/r-1)
for N in (1,3,7):
    ev=[];n=0
    for k in t:
        s=t[k]
        if s[:'2020'].mean()<5: continue
        n+=1; avg,nor=s.rolling(N).mean(),s.rolling(365,min_periods=180).median().shift(N); x=avg/nor; on=False;ok=0
        for y in range(2021,int(x.index[-1].year)+1):
            line=x[:str(y-1)].min()
            for d,v in x[str(y)].items():
                if on: ok=ok+1 if avg[d]>.5*usual else 0; on=ok<7      # against the normal from before the alarm
                elif v<line: ev.append((d,k,v,line)); on=True;ok=0;usual=nor[d]
    ev.sort(); E=pd.DataFrame(ev,columns=['day','strait','of normal','line before']); q=E.day.dt.year
    print(f"\nN={N}, {n} straits: alarms by year {q.value_counts().sort_index().to_dict()}")
    if not len(E): continue
    for h in (5,20,60): E[f'oil +{h}d']=[after(d,h) for d in E.day]
    w=[up[:d+pd.Timedelta(days=0)].iloc[-10:].any() for d in E.day]; E['price rang in the 2 weeks before']=w; first=[]
    for d in E.day: z=up[d:d+pd.Timedelta(days=60)]; first.append((z.idxmax()-d).days if z.any() else None)
    E['days until price rings']=first; print(E.round(2).to_string(index=False))
    for lab,m in (('2021-2025',q<2026),('2026',q>=2026)): print(f"  {lab}: {m.sum()} alarms, oil 20 trading days later {E.loc[m,'oil +20d'].mean():+.1%}, all days of those years {base['2021':'2025'].mean() if lab!='2026' else base['2026':].mean():+.1%}")
    h=E[(E.strait=='Strait of Hormuz')&(q==2026)]; print('  Hormuz 2026:',h.day.dt.strftime('%d %b').tolist() or 'missed')
