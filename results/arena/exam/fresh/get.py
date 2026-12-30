"""Fetch the new data into a folder (not kept in the repo). python get.py FOLDER     Sources: JODI, World Bank, CFTC, IMF PortWatch (IMF asks for permission before commercial use)."""
import sys,os,json,subprocess,urllib.parse as u; from concurrent.futures import ThreadPoolExecutor as T; O=sys.argv[1]; os.makedirs(O+'/jodi',exist_ok=True)
def get(url,f=None):
    for _ in range(4):
        p=subprocess.run(['curl','-sSLf','-m','70',url]+(['-o',f] if f else []),capture_output=True)
        if p.returncode==0: return p.stdout
    raise SystemExit(f'failed: {url[:120]} {p.stderr[:200]}')
J='https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/'; todo=[(J+(f'{y}.csv' if y<2026 else 'primaryyear2026.csv'),f'{O}/jodi/{y}.csv') for y in range(2002,2027)]+[('https://thedocs.worldbank.org/en/doc/18675f1d1639c7a34d463f59263ba0a2-0050012025/related/CMO-Historical-Data-Monthly.xlsx',O+'/wb.xlsx')]
with T(6) as t: list(t.map(lambda a:os.path.exists(a[1]) or get(*a),todo))
c={'oil':'067651','gas':'023651','heating oil':'022651','gasoline':'111659'}; json.dump({n:json.loads(get('https://publicreporting.cftc.gov/resource/72hh-3qpy.json?'+u.urlencode({'cftc_contract_market_code':k,'$limit':5000,'$order':'report_date_as_yyyy_mm_dd'}))) for n,k in c.items()},open(O+'/bets.json','w'))
P='https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Ports_Data/FeatureServer/0/query?'
def port(iso):
    o=[]
    while True:
        j=json.loads(get(P+u.urlencode({'where':f"ISO3='{iso}'",'groupByFieldsForStatistics':'date','orderByFields':'date','f':'json','resultOffset':len(o),'resultRecordCount':1000,'outStatistics':json.dumps([{'statisticType':'sum','onStatisticField':a,'outStatisticFieldName':b} for a,b in (('export_tanker','x'),('import_tanker','m'),('portcalls_tanker','n'))])})))
        if 'features' not in j: raise SystemExit(f'{iso}: {j}')
        o+=[f['attributes'] for f in j['features']]
        if len(j['features'])<1000: return iso,o
with T(6) as t: json.dump(dict(t.map(port,'SAU RUS IRQ ARE KWT IRN USA NOR NGA VEN BRA CAN QAT LBY AGO KAZ CHN IND KOR JPN NLD SGP'.split())),open(O+'/ports.json','w'))
