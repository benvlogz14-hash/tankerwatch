"""Which oil berths of 2022 does the free Open Waters feed hear right now? python results/live/feed_check.py (from the repo folder). Reads only."""
import json,urllib.request,sys,time,collections,numpy as np
sys.path.insert(0, __import__('os').getcwd())
from tankerwatch.analytics.gas_count import PIERS
from datetime import datetime,timezone,timedelta
d=json.load(open('tankerwatch/analytics/berths_2022.json')); V=d["votes"]
boxes=[(25.5,28.4,-98,-93),(28.4,31,-98,-95.05),(28.4,31,-95.05,-93),(25.5,29.4,-93,-88),(29.4,31,-93,-90.5),(29.4,31,-90.5,-88),(38.4,40.9,-75.8,-73.5),(33.3,34.1,-118.9,-117.9),(37.3,38.3,-123,-121.9),(48.3,49,-122.85,-122.3),(36.8,38.7,-76.8,-75.9),(31.8,32.3,-81.3,-80.7)]
S={};now=datetime.now(timezone.utc)
for b in boxes:
    u=f"https://ais.openwaters.io/v1/vessels?bbox={b[0]},{b[2]},{b[1]},{b[3]}&max_age=12h"
    r=json.load(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"ais-demo/1.0"}),timeout=40)); n=0
    for f in r["features"]:
        p=f["properties"]
        if p.get("kind")!="vessel" or p["source"].startswith(("aishub","aisstream")): continue
        S[p["mmsi"]]=(f["geometry"]["coordinates"][1],f["geometry"]["coordinates"][0],(now-datetime.fromisoformat(p["position_at"])).total_seconds()/3600,p["source"][:14],p); n+=1
    print(b,len(r["features"]),"kept",n,"TRUNCATED" if r.get("truncated") else "")
    time.sleep(1)
L=np.array([(a,o,h) for a,o,h,_,_ in S.values()])
def near(la,lo,km,h=12): return int(((np.hypot((L[:,0]-la)*111.2,(L[:,1]-lo)*111.2*np.cos(np.radians(la)))<=km)&(L[:,2]<=h)).sum())
R={"Corpus Christi":lambda a,o:a<28.3 and o<-96.5,"Freeport/Houston/Galveston":lambda a,o:28.3<=a<30.2 and -96.5<=o<-94.2,"Beaumont/Lake Charles":lambda a,o:28.3<=a<30.5 and -94.2<=o<-92.8,"Louisiana/Mississippi":lambda a,o:28<=a<31 and -92.8<=o<-88,"Delaware/New York":lambda a,o:38<a<41.5 and -76<o<-73,"Los Angeles":lambda a,o:33<a<34.5 and -119.5<o<-117.5,"San Francisco":lambda a,o:37<a<38.5 and -123.5<o<-121,"Puget Sound":lambda a,o:48<a<49.1 and -123.5<o<-122}
tot=collections.Counter();ok=collections.Counter()
for a,o,s,m in V:
    k=next((n for n,f in R.items() if f(a,o)),"other"); tot[k]+=1; ok[k]+=near(a,o,5)>0
T=sum(tot.values())
for k,n in tot.most_common(): print(f"{k:28s} {n:5d} stops of 2022 ({n/T:4.0%})  berth heard within 5 km in 12 h: {ok[k]/n:4.0%}")
print("ALL",f"{sum(ok.values())/T:.0%}")
for k,(a,o) in PIERS.items(): print("gas pier",k,"ships within 5 km, 12 h:",near(a,o,5),"| 1 h:",near(a,o,5,1))
print("fields seen",collections.Counter(x for v in S.values() for x in v[4]).most_common(30)); print("sources",collections.Counter(v[3] for v in S.values()).most_common(8))
