"""Big drops only: a chokepoint's weekly tankers fall 25 % or more below the 3 months before. What did oil do BEFORE we could know (event to +14 days) and AFTER? python shocks.py outside.json (TW_WEB set)"""
import os,sys,json,numpy as np,pandas as pd
c=pd.read_csv(os.environ['TW_WEB']+'/choke.csv',parse_dates=['date']); P=json.load(open(sys.argv[1]))['USO']; p=pd.Series(P['close'],pd.to_datetime(P['date'])); t=c.pivot_table(index='date',columns='portname',values='n_tanker'); at=lambda d:p.asof(d)
for k in ('Strait of Hormuz','Bab el-Mandeb Strait','Suez Canal','Bosporus Strait','Malacca Strait','Panama Canal','Cape of Good Hope'):
    if k not in t: continue
    x=t[k].rolling(7).mean()/t[k].rolling(91).mean().shift(7)-1; ev=[];last=None
    for d in x.index[x<-.25]:
        if last is None or (d-last).days>90: ev.append(d)
        last=d
    print(f"\n{k}: normal {t[k].mean():.0f} tankers a day, {len(ev)} big drops")
    for d in ev:
        a,b,e=d-pd.Timedelta(days=7),d+pd.Timedelta(days=14),d+pd.Timedelta(days=44); f=lambda u,v:f"{at(v)/at(u)-1:+.0%}" if v<=p.index[-1] else 'too new'
        print(f"  {d.date()} ships {x[d]:+.0%} (lowest in 60 days {x[d:d+pd.Timedelta(days=60)].min():+.0%}) | oil the week before {f(a,d)}, next 14 days {f(d,b)}, the month after we would know {f(b,e)}")
