"""Was 'oil by rule + US stocks + long bonds + gold' only a lucky choice of four? python spread_check.py PYSYSTEMTRADE_DIR      (futures prices, so without interest on cash; equal parts, evened out monthly)
Jeffrey chose on 2006-2026. 1988-2005 was not looked at when choosing. Every trio of 24 markets with long histories is tried as a partner for the same oil rule."""
import sys,os,itertools,numpy as np,pandas as pd; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H+'/../../curve_world',H+'/../../calls',H+'/../../hundred_million',H+'/../../ten_million']
import run
def load(d,s):                                   # like world.load, but keeps days without a second futures month: world.load drops them, and with them most US stock days before 1999
    f=f'{d}/data/futures/'; m=pd.read_csv(f+f'multiple_prices_csv/{s}.csv',parse_dates=[0],index_col=0).PRICE; a=pd.read_csv(f+f'adjusted_prices_csv/{s}.csv',parse_dates=[0],index_col=0).iloc[:,0]
    m.index=m.index.normalize(); a.index=a.index.normalize(); m=m.groupby(level=0).last(); a=a.groupby(level=0).last().dropna(); a=a[a.index.dayofweek<5]; p=a+(m.reindex(a.index)-a).ffill().bfill()
    return pd.DataFrame({'r':(a.diff()/p.shift(1).abs()).clip(-.5,.5)}).dropna()
B='SP500 FTSE100 HANG US20 US10 GOLD SILVER PLAT PALLAD AUD CAD CHF GBP JPY CORN WHEAT SOYBEAN SOYOIL COCOA COTTON2 SUGAR11 LIVECOW FEEDCOW LEANHOG'.split(); idx=pd.bdate_range('1987-06-17','2023-12-29'); P={}
for k in B: d=load(sys.argv[1],k); P[k]=(1+d.r).cumprod().reindex(idx,method='ffill'); g=np.diff(d.index[d.index>='1988']).max()/np.timedelta64(1,'D'); print('longest hole',k,int(g),'days') if g>30 else None
o=(1+run.markets(sys.argv[1])['US oil'].r).cumprod(); w=(o>o.rolling(100).mean()).astype(float).shift(2).fillna(0); r=o.pct_change().fillna(0); P['oil by rule']=(1+w*r-.0015*w.diff().abs().fillna(0)).cumprod().reindex(idx,method='ffill'); P['oil held']=o.reindex(idx,method='ffill')
X=pd.DataFrame(P)['1987-12-31':]; me=X.groupby([X.index.year,X.index.month]).transform('last'); last=X.index.to_series().groupby([X.index.year,X.index.month]).transform('max')==X.index.to_series(); base=X.where(last).shift(1).ffill(); G=(X/base).iloc[1:]; Y=G.index
def mix(c):
    v=G[list(c)].mean(axis=1); first=last.shift(1).iloc[1:].fillna(True).astype(bool); return v/v.shift(1).where(~first,1.)-1
T=(('1988','2005'),('2006','2023')); 
def st(x): e=(1+x).cumprod(); mo=(1+x).groupby([x.index.year,x.index.month]).prod()-1; y=(1+x).groupby(x.index.year).prod()-1; wk=(1+x).resample('W').prod()-1; return dict(steady=x.mean()/x.std()*252**.5,weeks=(wk>0).mean(),months=(mo>0).mean(),years=(y>0).mean(),money=1000*e.iloc[-1],fall=1-(e/e.cummax()).min())
def show(n,c): x=mix(c); print(f'{n:36}',' | '.join(f"{a}-{b}: weeks {z['weeks']:.0%} months {z['months']:.0%} years {z['years']:.0%} ${z['money']:6,.0f} fall {z['fall']:.0%} steady {z['steady']:.2f}" for a,b in T for z in [st(x[a:b])]))
hand=('oil by rule','SP500','US20','GOLD')
for n,c in (('Jeffrey, oil by rule',hand),('the same, oil held',('oil held',)+hand[1:]),('without oil',hand[1:]),('without stocks',('oil by rule','US20','GOLD')),('without bonds',('oil by rule','SP500','GOLD')),('without gold',hand[:3]),('only stocks',('SP500',)),('only oil by rule',('oil by rule',)),('only oil, held',('oil held',)),('stocks and bonds',('SP500','US20')),('all 24 and the oil rule',B+['oil by rule'])): show(n,c)
R=[]
for c in itertools.combinations(B,3):
    x=mix(('oil by rule',)+c); a,b=st(x['1988':'2005']),st(x['2006':'2023']); R.append((c,a,b))
h=next(q for q in R if set(q[0])=={'SP500','US20','GOLD'}); print(f'\nAll {len(R)} trios beside the oil rule. The hand-picked trio is better than this share of them:')
for t,i in (('1988-2005',1),('2006-2023',2)): print('  ',t,{k:f"{np.mean([(q[i][k]<h[i][k]) if k!='fall' else q[i][k]>h[i][k] for q in R]):.0%} (middle {np.median([q[i][k] for q in R]):.2f})" for k in ('steady','weeks','months','years','money','fall')})
s=np.array([[q[1]['steady'],q[2]['steady']] for q in R]); print(f'   link between the two halves over all trios: {np.corrcoef(pd.DataFrame(s).rank().T)[0,1]:.2f}'); q=max(R,key=lambda q:q[1]['steady']); print('   best trio of 1988-2005:',q[0],f"steady {q[1]['steady']:.2f}, then {q[2]['steady']:.2f}, better than {np.mean(s[:,1]<q[2]['steady']):.0%} of all in 2006-2023"); top=np.argsort(-s[:,0])[:100]; print(f'   best 100 of 1988-2005: middle {np.median(s[top,1]):.2f} in 2006-2023, all trios {np.median(s[:,1]):.2f}')
x=mix(hand); y=(1+x).groupby(x.index.year).prod()-1; print('\nyear by year',{int(k):f'{v:+.0%}' for k,v in y.items()}); one=X['oil by rule']; print('60 % of months up or more in both halves:',sum(q[1]['months']>=.6 and q[2]['months']>=.6 for q in R),'of',len(R),'trios')
