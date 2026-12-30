"""Does tanker cargo per country (IMF PortWatch, 22 countries, from 2019, used 10 days late) say where oil goes next? Blind: each month every fact gets the sign and size it had so far, the sum decides in or out of US oil.
Luck = the same with the port facts slid to other days, 500 times. python ports.py PST outside.json FOLDER_WITH_PORTS"""
import sys,os,json,tempfile; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H,H+'/../endless']; import endless as e,numpy as np,pandas as pd
P=json.load(open(sys.argv[3]+'/ports.json')); p=e.c.daily(sys.argv[1],sys.argv[2])[0]; k=next(iter(p)); p=p[k][0]['2019':]; ix=p.index; r=p.pct_change().fillna(0).to_numpy(); cols=[];names=[]
for iso,rows in P.items():
    g=pd.DataFrame(rows); g.index=pd.to_datetime(g.date); g=g[['x','m','n']].astype(float).asfreq('D')
    for c,t in (('x','cargo out'),('m','cargo in'),('n','tanker visits')):
        q=np.log1p(g[c].rolling(28,min_periods=20).mean())-np.log1p(g[c].rolling(180,min_periods=120).mean()); q=((q-q.rolling(365,min_periods=150).mean())/q.rolling(365,min_periods=150).std()).clip(-3,3); q.index=q.index+pd.Timedelta(days=10); cols.append(q.reindex(ix,method='ffill',tolerance=pd.Timedelta(days=10))); names.append(f'{iso} {t}')
Z=pd.concat(cols,axis=1); a=int(np.argmax(Z.notna().mean(axis=1).to_numpy()>.9)); Z=Z.fillna(0).to_numpy()[a:]; r=r[a:]; ix=ix[a:]; n=len(r); print(k,ix[0].date(),'to',ix[-1].date(),n,'days,',len(names),'port facts')
def world(Z,hz):
    f=np.full(n,np.nan); c=np.cumsum(np.log1p(r)); f[:n-1-hz]=c[1+hz:]-c[1:-hz]; f=np.clip(f,-.2,.2); s=np.zeros(n)
    for i in range(250,n,21): t=i-1-hz; b=(Z[:t]*(f[:t]-np.nanmean(f[:t]))[:,None]).mean(0); s[i:i+21]=Z[i:i+21]@b
    w=(s[250:]>=0)*1.; pos=np.concatenate([[0,0],w[:-2]]); x=np.log1p(pos*r[250:])-.0015*np.abs(np.diff(pos,prepend=0)); g=f[250:]; ok=~np.isnan(g); return x.sum(),np.corrcoef(s[250:][ok],g[ok])[0,1],((s[250:]<0)&(g<0))[ok].sum()/max((s[250:]<0)[ok].sum(),1),w.mean()
hold=np.log1p(r[250:]).sum(); print(f'blind from {ix[250].date()}: holding $1,000 -> {1000*np.exp(hold):,.0f}')
for hz in (5,21):
    m=world(Z,hz); L=np.array([world(np.roll(Z,int(q),0),hz) for q in np.linspace(60,n-60,500)]); print(f'{hz:2} days ahead: $1,000 -> {1000*np.exp(m[0]):,.0f}, in oil {m[3]:.0%}, drop calls right {m[2]:.0%}, link with the next move {m[1]:+.2f} | better than {np.mean(L[:,0]<m[0]):.0%} of lucky worlds in money, {np.mean(L[:,1]<m[1]):.0%} in link')
