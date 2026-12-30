"""New data as yes/no facts, each only from the day it was out. Packs: +world (World Bank prices of 60 goods, month end + 7 days), +countries (JODI oil reports, month end + 85 days),
+bets (CFTC, who holds what, Tuesday + 6 days), +ports (IMF PortWatch, tanker cargo per country, + 10 days, from 2019). JODI and PortWatch are today's versions: later corrections are in them, a small peek we cannot remove."""
import json,glob,os,numpy as np,pandas as pd
def z(x,n,m): return (x-x.rolling(n,min_periods=m).mean())/x.rolling(n,min_periods=m).std()
# CFTC reports that came weeks late (shutdowns of 2013, 2018-19 and 2025, the ION outage of 2023): first report held back, last one, day all were out. Whole backlog taken as out on its last day, so later than it really was. CFTC releases 6745-13, 7864-19 (first up-to-date report 8 March 2019), 8662-23, and its December 2025 notice (cleared by 23 January 2026). Only with TW_LATE=1.
LATE=[('2013-10-01','2013-11-05','2013-11-12'),('2018-12-24','2019-03-05','2019-03-12'),('2023-01-31','2023-03-14','2023-03-28'),('2025-09-30','2026-01-20','2026-01-27')]
def out_day(ix,lag):
    o=pd.DatetimeIndex(ix)+pd.Timedelta(days=lag)
    if os.environ.get('TW_LATE'):
        for a,b,c in LATE: o=o.where(~((ix>=a)&(ix<=b)),np.maximum(o,pd.Timestamp(c)))
    return pd.DatetimeIndex(np.maximum.accumulate(o.values))
def facts(folder,days):
    cols=[];meta=[]
    def add(pack,name,x,lag,tol):
        x=x.replace([np.inf,-np.inf],np.nan).dropna()
        if len(x)<30: return
        x=x[~x.index.duplicated(keep='last')].sort_index(); x.index=out_day(x.index,lag) if pack=='+bets' else x.index+pd.Timedelta(days=lag); x=x[~x.index.duplicated(keep='last')]; v=x.reindex(days,method='ffill',tolerance=pd.Timedelta(days=tol)).to_numpy(float)
        with np.errstate(invalid='ignore'):
            for q in (-1,0,1): cols.extend([v>q,v<q]); meta.extend([(pack,name,q,1),(pack,name,q,0)])
    if os.path.exists(folder+'/wb.xlsx'):
        w=pd.read_excel(folder+'/wb.xlsx',sheet_name='Monthly Prices',header=None); names=w.iloc[4]; d=w.iloc[6:]; ix=pd.to_datetime(d[0].str.replace('M','-'))+pd.offsets.MonthEnd(0)
        for c in range(1,w.shape[1]):
            x=np.log(pd.to_numeric(d[c],errors='coerce')); x.index=ix
            for k in (1,3,12): add('+world',f'{str(names[c]).strip()} {k} months',z(x.diff(k),120,48),7,40)
    if glob.glob(folder+'/jodi/*.csv'):
        J=pd.concat([pd.read_csv(f,dtype=str,usecols=[0,1,2,3,4,5]) for f in sorted(glob.glob(folder+'/jodi/*.csv'))]); J=J[(J.ENERGY_PRODUCT=='CRUDEOIL')&(J.UNIT_MEASURE=='KBBL')&J.FLOW_BREAKDOWN.isin(['INDPROD','TOTEXPSB','CLOSTLV','REFINOBS','TOTIMPSB'])]; J['v']=pd.to_numeric(J.OBS_VALUE,errors='coerce'); J=J[J.v>0]
        T=J.pivot_table(index='TIME_PERIOD',columns=['FLOW_BREAKDOWN','REF_AREA'],values='v',aggfunc='last'); T.index=pd.to_datetime(T.index)+pd.offsets.MonthEnd(0); T=T.asfreq('ME')
        for f in T.columns.levels[0]:
            A=np.log(T[f]); big=T[f].mean().where(A.notna().sum()>150).dropna().nlargest(10).index
            for a in big: add('+countries',f'{f} {a} 1 year',z(A[a].diff(12),96,24),85,45); add('+countries',f'{f} {a} 3 months',z(A[a].diff(3)-A[a].diff(3).shift(12),96,24),85,45)
            both=T[f][big]; ok=both.notna()&both.shift(12).notna(); add('+countries',f'{f} big ten 1 year',z(np.log(both.where(ok).sum(axis=1)/both.shift(12).where(ok).sum(axis=1)),96,24),85,45)
    for n,rows in json.load(open(folder+'/bets.json')).items():
        g=pd.DataFrame(rows); g.index=pd.to_datetime(g.report_date_as_yyyy_mm_dd); f=lambda c:pd.to_numeric(g[c],errors='coerce'); oi=f('open_interest_all')
        L={'funds':('m_money_positions_long_all','m_money_positions_short_all'),'oil firms':('prod_merc_positions_long','prod_merc_positions_short'),'others':('other_rept_positions_long','other_rept_positions_short')}
        for who,(a,b) in L.items():
            net=(f(a)-f(b))/oi; add('+bets',f'{n}, {who} net',z(net,104,40),6,14); add('+bets',f'{n}, {who} net, month',z(net.diff(4),104,40),6,14)
        add('+bets',f'{n}, open bets 3 months',z(np.log(oi).diff(13),104,40),6,14)
    for iso,rows in (json.load(open(folder+'/ports.json')) if os.path.exists(folder+'/ports.json') else {}).items():
        g=pd.DataFrame(rows); g.index=pd.to_datetime(g.date); g=g[['x','m','n']].astype(float).asfreq('D')
        for c,t in (('x','tanker cargo out'),('m','tanker cargo in'),('n','tanker visits')):
            s=g[c].rolling(28,min_periods=20).mean(); add('+ports',f'{iso} {t} 4 weeks',z(np.log1p(s)-np.log1p(g[c].rolling(180,min_periods=120).mean()),365,150),10,10)
    return np.array(cols,np.float32).T,meta
