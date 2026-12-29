"""Fresh material from the web, each used only after it was really out: CFTC positions 6 days after the Tuesday they describe, war risk (Iacoviello) 10 days, policy worry 5, US cold 5, oil fear index same close."""
from material import *; W=os.environ.get('TW_WEB','')
def web(days):
    o={}
    def add(n,x,lag,tol=15):
        x=x.dropna().sort_index(); x=x[~x.index.duplicated(keep='last')]; x.index=x.index+pd.Timedelta(days=lag); x=x.reindex(days,method='ffill',tolerance=pd.Timedelta(days=tol)); o[n+' high']=x>0; o[n+' low']=x<0
    z=lambda s,n:(s-s.rolling(n).mean())/s.rolling(n).std()
    g=pd.DataFrame(json.load(open(W+'/cot_leg.json'))); g.index=pd.to_datetime(g.report_date_as_yyyy_mm_dd); f=lambda c:pd.to_numeric(g[c]).sort_index(); oi=f('open_interest_all'); net=(f('noncomm_positions_long_all')-f('noncomm_positions_short_all'))/oi; com=(f('comm_positions_long_all')-f('comm_positions_short_all'))/oi
    add('speculators against their year',z(net,52),6,20); add('speculators very',z(net,52).abs()-1.5,6,20); add('speculators month change',net.diff(4),6,20); add('oil companies hedging against year',z(com,52),6,20); add('open bets 3 months',np.log(oi).diff(13),6,20)
    r=pd.read_csv(W+'/gpr.csv',parse_dates=['date'],index_col='date'); add('war risk month against year',r.GPRD.rolling(30).mean()-r.GPRD.rolling(365).mean(),10); add('war threats week against 3 months',r.GPRD_THREAT.rolling(7).mean()-r.GPRD_THREAT.rolling(90).mean(),10); add('war acts week against 3 months',r.GPRD_ACT.rolling(7).mean()-r.GPRD_ACT.rolling(90).mean(),10)
    e=pd.read_csv(W+'/epu.csv').apply(pd.to_numeric,errors='coerce').dropna(); e=pd.Series(e.daily_policy_index.to_numpy(),pd.to_datetime(e[['year','month','day']].astype(int))); add('policy worry month against year',e.rolling(30).mean()-e.rolling(365).mean(),5)
    h=pd.read_csv(W+'/heating.csv',index_col=0,parse_dates=True).iloc[:,0]; n=h.groupby([h.index.month,h.index.day]).transform(lambda x:x.expanding().mean().shift(1)); add('US colder than usual, 2 weeks',(h-n).rolling(14).mean(),5)
    v=pd.read_csv(W+'/ovx.csv',index_col=0,parse_dates=True).iloc[:,0]; add('oil fear index against its year',v-v.rolling(250).mean(),0,7); return o
