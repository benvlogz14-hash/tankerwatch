"""Dress rehearsal of the Wednesday number: the ships of June to December 2025 go through the app's own database and code, Monday by Monday, knowing only what was out by then.
python results/live/rehearsal.py   These weeks are used up: this shows that the machine works, not that the guess is good."""
import sys,asyncio,time,os; sys.path[:0]=["."]; import pandas as pd,numpy as np
from datetime import date,datetime,timedelta,timezone
from tankerwatch.db import Database; from tankerwatch.analytics import wednesday as wed,gas_count as gas
import tempfile; f=tempfile.mkdtemp()+"/x.sqlite"
d=pd.read_csv("results/ships/tracks_2025.csv.xz",parse_dates=["BaseDateTime"],low_memory=False); d=d[d.BaseDateTime>="2025-06-01"].sort_values("BaseDateTime"); print(len(d),list(d.columns))
sz=d.dropna(subset=["Length","Width"]).groupby("MMSI")[["Length","Width"]].agg(lambda x:x.mode().iloc[0])
e=pd.read_csv("results/ships/donald/eia.csv",parse_dates=["week"]).set_index("week"); y=(e.sea-e.exports).dropna(); y.index=[i.date() for i in y.index]
o=pd.read_csv("results/ships/donald/lng_2025.csv",parse_dates=["week_to"]).set_index("week_to")["all"]
async def main():
    db=Database(f); await db.connect(); now=[None]
    await db.conn.executescript(wed.HEARD_TABLE+wed.TABLES+gas.TABLES)
    await db.conn.executemany("INSERT INTO vessels (mmsi,ship_type,length_m,beam_m) VALUES (?,?,?,?)",[(int(m),80,float(a),float(b)) for m,a,b in sz.itertuples()])
    t=[x+"+00:00" for x in d.BaseDateTime.dt.strftime("%Y-%m-%dT%H:%M:%S")]; n=lambda s:[None if z!=z else float(z) for z in s]
    await db.conn.executemany("INSERT INTO positions (mmsi,ts,lat,lon,sog_kn,nav_status,draught_m,source) VALUES (?,?,?,?,?,?,?,'aisstream')",list(zip(map(int,d.MMSI),t,n(d.LAT),n(d.LON),n(d.SOG),[None if z!=z else int(z) for z in d.Status],n(d.Draft))))
    await db.conn.executemany("INSERT OR IGNORE INTO ships_heard VALUES (?,?,9)",[(h.strftime("%Y-%m-%dT%H:00:00+00:00"),"US Gulf coast") for h in pd.to_datetime(d.BaseDateTime.dt.floor("h").unique())]); await db.conn.commit()
    w=gas.PierWatch(); [w.size(int(m),a,b) for m,a,b in sz.itertuples()]
    day=None
    for m,la,lo,k,ts in zip(d.MMSI,d.LAT,d.LON,d.SOG,d.BaseDateTime):
        if day!=ts.date(): await w.store(db); day=ts.date()
        w.add(int(m),la,lo,k,ts.to_pydatetime().replace(tzinfo=timezone.utc))
    await w.store(db)
    async def get(): return {k:v for k,v in y.items() if wed.due(k)<=now[0]}
    async def official(have,since): return {i.date():int(v) for i,v in o.items() if i.date()>since and i.date() not in have and datetime.combine(i.date()+timedelta(1),datetime.min.time(),timezone.utc)+timedelta(hours=19)<=now[0]}
    async def ears(db,n): return await gas.check(db,n,official)
    m=datetime(2025,6,9,12,30,tzinfo=timezone.utc)
    while m<datetime(2025,12,30,tzinfo=timezone.utc):
        for add in (0,51):
            now[0]=m+timedelta(hours=add); a=time.time(); await wed.step(db,now[0],get,ears)
        m+=timedelta(7)
    print("last step",round(time.time()-a,2),"s"); q=pd.DataFrame([dict(r) for r in await wed._rows(db,"SELECT * FROM wednesday_lines ORDER BY week")]); print(q[["week","counted","why","j3","blend","plain","actual"]].round(0).to_string()); print({k:v for k,v in wed.verdict(q.to_dict("records")).items()}); await db.close()
asyncio.run(main())
