"""Does the curve rule work where nobody looked yet? Untouched rule: own it only while the later futures month is cheaper. Long only, one day late, 0.15 % a side.
Data: public futures files of robcarver17/pysystemtrade (data/futures), not stored here. python world.py DIR"""
import sys,numpy as np,pandas as pd,os
G={'energy':'CRUDE_W BRENT-LAST GASOIL HEATOIL GASOILINE GAS_US','metals':'GOLD SILVER COPPER PLAT PALLAD ALUMINIUM_LME','grains':'CORN WHEAT REDWHEAT SOYBEAN SOYMEAL SOYOIL OAT RICE','softs':'COCOA COFFEE SUGAR11 COTTON2 OJ','animals':'LIVECOW FEEDCOW LEANHOG'}
def load(d,s):
    f=f'{d}/data/futures/'; m=pd.read_csv(f+f'multiple_prices_csv/{s}.csv',parse_dates=[0],index_col=0); a=pd.read_csv(f+f'adjusted_prices_csv/{s}.csv',parse_dates=[0],index_col=0).iloc[:,0]
    m.index=m.index.normalize(); a.index=a.index.normalize(); m=m.groupby(level=0).last(); a=a.groupby(level=0).last(); mo=lambda x:(x//10000)*12+(x//100)%100
    m=m[m.index.dayofweek<5]; gap=mo(m.CARRY_CONTRACT)-mo(m.PRICE_CONTRACT); far=np.where(gap>0,m.CARRY,m.PRICE); near=np.where(gap>0,m.PRICE,m.CARRY)
    slope=pd.Series((far/near-1)*12/gap.abs().replace(0,np.nan),m.index).where(lambda x:x.abs()<5).ffill(limit=10); r=a.reindex(m.index).ffill().diff()/m.PRICE.ffill().shift(1).abs()
    return pd.DataFrame({'r':r.clip(-.5,.5),'slope':slope}).dropna(subset=['r'])      # a day without a second month keeps its price; the curve then says nothing (found by Donald)
def run(w,r,c=.0015):
    l=np.zeros_like(w); l[2:]=w[:-2]; p=np.zeros_like(l); p[1:]=l[:-1]; return l*r-abs(l-p)*c
def st(x): e=np.cumprod(1+x); return e[-1],1-(e/np.maximum.accumulate(e)).min(),x.mean()/x.std()*252**.5
if __name__=='__main__':
    R={};H={};D={}
    print(f"{'market':14}{'from':>6}{'rule $':>9}{'hold $':>9}{'fall':>6}{'hold':>6}{'steady':>7}{'hold':>6}{'in':>5}{'beats luck':>11}"); rng=np.random.default_rng(5)
    for g,v in G.items():
        for s in v.split():
            try: d=load(sys.argv[1],s)
            except Exception as e: print(s,'missing',type(e).__name__); continue
            if len(d)<1000: print(s,'too few days'); continue
            w=(d.slope<0).to_numpy(float); r=d.r.to_numpy(); x=run(w,r); a,b=st(x),st(r); T=len(r); l=np.mean([np.prod(1+run(np.roll(w,int(z)),r))<a[0] for z in rng.integers(120,T-120,300)]); D[s]=(g,d); R[s]=pd.Series(x,d.index);H[s]=pd.Series(r,d.index)
            print(f"{s:14}{d.index[0].year:6}{1000*a[0]:9,.0f}{1000*b[0]:9,.0f}{a[1]:6.0%}{b[1]:6.0%}{a[2]:7.2f}{b[2]:6.2f}{w.mean():5.0%}{l:11.0%}")
    n=len(R); print('beats holding in',sum(st(R[s].to_numpy())[0]>st(H[s].to_numpy())[0] for s in R),'of',n,'| steadier in',sum(st(R[s].to_numpy())[2]>st(H[s].to_numpy())[2] for s in R),'of',n)
    def book(S,sh=None):
        o=[]
        for s in S:
            d=D[s][1]; w=(d.slope<0).to_numpy(float); w=w if sh is None else np.roll(w,sh%len(w)); o.append(pd.Series(run(w,d.r.to_numpy()),d.index))
        return pd.concat(o,axis=1).mean(axis=1)
    for nm,S in [('all markets, equal parts',list(D)),('without oil and fuels',[s for s in D if D[s][0]!='energy'])]+[(g,[s for s in D if D[s][0]==g]) for g in G]:
        a=book(S); b=pd.concat([H[s] for s in S],axis=1).mean(axis=1); sa=st(a.to_numpy()); sb=st(b.to_numpy()); l=np.mean([st(book(S,int(z)).to_numpy())[2]<sa[2] for z in rng.integers(120,12000,200)]); m=lambda x:np.mean(x.groupby([x.index.year,x.index.month]).sum()>0); y=lambda x:np.mean(x.groupby(x.index.year).sum()>0)
        late=st(a['2010':].to_numpy()); lb=st(b['2010':].to_numpy())
        print(f"{nm:26} $1,000 -> {1000*sa[0]:,.0f} (hold {1000*sb[0]:,.0f}), fall {sa[1]:.0%} ({sb[1]:.0%}), steady {sa[2]:.2f} ({sb[2]:.2f}), months won {m(a):.0%} ({m(b):.0%}), years {y(a):.0%} ({y(b):.0%}), beats luck {l:.0%} | since 2010 steady {late[2]:.2f} ({lb[2]:.2f})")
