"""Only the ports, year by year and country by country, each saved as it comes. python get_ports.py FOLDER"""
import sys,os,json,time; from concurrent.futures import ThreadPoolExecutor as T; import subprocess,urllib.parse as u; O=sys.argv[1]; os.makedirs(O+'/p',exist_ok=True)
P='https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Ports_Data/FeatureServer/0/query?'; C='SAU RUS IRQ ARE KWT IRN USA NOR NGA VEN BRA CAN QAT LBY AGO KAZ CHN IND KOR JPN NLD SGP'.split()
def one(a):
    iso,y=a; f=f'{O}/p/{iso}{y}.json'
    if os.path.exists(f): return 1
    q=P+u.urlencode({'where':f"ISO3='{iso}' AND year={y}",'groupByFieldsForStatistics':'date','orderByFields':'date','f':'json','resultRecordCount':1000,'outStatistics':json.dumps([{'statisticType':'sum','onStatisticField':a,'outStatisticFieldName':b} for a,b in (('export_tanker','x'),('import_tanker','m'),('portcalls_tanker','n'))])})
    for i in range(5):
        r=subprocess.run(['curl','-sSf','-m','60',q],capture_output=True)
        try: rows=[z['attributes'] for z in json.loads(r.stdout)['features']]
        except Exception: time.sleep(2+3*i); continue
        open(f+'.new','w').write(json.dumps(rows)); os.replace(f+'.new',f); return 1
    print('missing',a,(r.stderr or r.stdout)[:150],flush=True); return 0
W=[(c,y) for y in range(2019,2027) for c in C]
with T(4) as t: ok=sum(t.map(one,W))
print(ok,'of',len(W)); json.dump({c:sum((json.load(open(f'{O}/p/{c}{y}.json')) for y in range(2019,2027) if os.path.exists(f'{O}/p/{c}{y}.json')),[]) for c in C},open(O+'/ports.json','w'))
