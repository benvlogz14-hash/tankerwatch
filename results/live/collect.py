"""The data sheet that grows by itself. Every run writes down each number that is new OR was changed by its source, with the moment WE saw it, and never touches an old line.
So later tests can use exactly what was known on a day, corrections included. Only free data of US offices, which may be shared: EIA (oil stocks, output, trade, prices), CFTC (who bets on what), NOAA (heating and cooling need).
python results/live/collect.py            First run: the last 400 days, marked 'backfill' (we did not see those on the day)."""
import csv,io,json,subprocess,sys,urllib.parse as u
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from pathlib import Path
import pandas as pd
F=Path(__file__).resolve().with_name('datasheet.csv'); NOW=datetime.now(timezone.utc); OLD=(NOW-timedelta(days=400)).date().isoformat()
def get(url): p=subprocess.run(['curl','-sSLf','-m','50','--retry','3',url],capture_output=True); p.check_returncode(); return p.stdout
EIA={'crude stocks':'WCESTUS1w','crude stocks Cushing':'W_EPC0_SAX_YCUOK_MBBLw','gasoline stocks':'WGTSTUS1w','diesel stocks':'WDISTUS1w','strategic reserve':'WCSSTUS1w','crude output':'WCRFPUS2w','crude imports':'WCRIMUS2w','crude exports':'WCREXUS2w','refineries busy %':'WPULEUS3w','oil products used':'WRPUPUS2w','US oil price':'RWTCd','Brent price':'RBRTEd'}
BETS={'oil':'067651','Brent':'06765T','gasoline':'111659','heating oil':'022651','natural gas':'023651','gold':'088691','copper':'085692'}
WHO={'open bets':('open_interest_all',),'funds net':('m_money_positions_long_all','m_money_positions_short_all'),'oil firms net':('prod_merc_positions_long','prod_merc_positions_short'),'swap banks net':('swap_positions_long_all','swap__positions_short_all'),'others net':('other_rept_positions_long','other_rept_positions_short')}
def eia(n,s): x=pd.read_excel(io.BytesIO(get(f'https://www.eia.gov/dnav/pet/hist_xls/{s}.xls')),sheet_name='Data 1',header=None).iloc[3:,:2].dropna(); return [('EIA',n,str(d)[:10],float(v)) for d,v in x.itertuples(index=False)]
def cftc(n,code):
    q='https://publicreporting.cftc.gov/resource/72hh-3qpy.json?'+u.urlencode({'cftc_contract_market_code':code,'$limit':60,'$order':'report_date_as_yyyy_mm_dd DESC'}); o=[]
    for r in json.loads(get(q)):
        for w,c in WHO.items():
            if all(k in r for k in c): o.append(('CFTC',f'{n}: {w}',r['report_date_as_yyyy_mm_dd'][:10],float(r[c[0]])-(float(r[c[1]]) if len(c)>1 else 0)))
    if not o: raise ValueError('empty answer')
    return o
def noaa(n,kind,y):
    l=get(f'https://ftp.cpc.ncep.noaa.gov/htdocs/degree_days/weighted/daily_data/{y}/Population.{kind}.txt').decode().splitlines(); d=next(x for x in l if x.startswith('Region|')).split('|')[1:]; v=next(x for x in l if x.startswith('CONUS|')).split('|')[1:]; return [('NOAA',n,f'{a[:4]}-{a[4:6]}-{a[6:8]}',float(b)) for a,b in zip(d,v) if b.strip() and float(b)>=0]
JOBS=[(eia,n,s) for n,s in EIA.items()]+[(cftc,n,c) for n,c in BETS.items()]+[(noaa,n,k,y) for n,k in (('US heating need','Heating'),('US cooling need','Cooling')) for y in sorted({(NOW-timedelta(days=20)).year,NOW.year})]
def main():
    known={}; first=not F.exists()
    if not first:
        for r in csv.DictReader(F.open()): known[r['source'],r['series'],r['for_date']]=float(r['value'])
    def job(a):
        try: return a,a[0](*a[1:]),None
        except Exception as e: return a,[],type(e).__name__
    with ThreadPoolExecutor(6) as t: R=list(t.map(job,JOBS))
    bad=[f'{a[0].__name__} {a[1]} ({e})' for a,_,e in R if e and not (a[0] is noaa and a[3]==NOW.year and NOW.timetuple().tm_yday<8)]
    if first and bad: sys.exit('First run must be complete, nothing written. Missing: '+', '.join(bad))
    new=changed=0
    with F.open('a',newline='') as f:
        w=csv.writer(f)
        if first: w.writerow(['seen_utc','source','series','for_date','value','note'])
        for _,rows,_ in R:
            for s,n,d,v in rows:
                k=(s,n,d)
                if d<OLD or known.get(k)==v: continue
                note='backfill' if first else 'corrected' if k in known else ''; changed+=note=='corrected'; new+=note!='corrected'; known[k]=v; w.writerow([NOW.isoformat(timespec='seconds'),s,n,d,f'{v:g}' if abs(v)<1e5 else f'{v:.0f}',note])
    print(f"data sheet: {new} new numbers, {changed} corrected by their source, {len(known):,} in all, {len({k[1] for k in known})} series."+(' NOT reached: '+', '.join(bad) if bad else ' All sources reached.'))
if __name__=='__main__':
    main()
    try: import shocks_live; shocks_live.main()
    except Exception as e: print('shock watch NOT updated:',type(e).__name__,e)
