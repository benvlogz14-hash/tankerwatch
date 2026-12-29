"""Calls an hour, a day and a week ahead. A call is made at a close, bought at the NEXT close, held for its time. Rules are every PAIR of yes/no facts.
Learning: start with the first stretch, take the 200 best up-rules and 200 best down-rules so far, let them vote on the next stretch blind, then learn from it too.
python calls.py day|hour PST outside.json hourly.json [worlds] [deep]    worlds: the facts are slid against the prices, so any skill is luck. 0.15 % a side."""
import sys,os,json,time,numpy as np,pandas as pd; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H+'/../hundred_million',H+'/../ten_million']
COST=.0015; TOP=200; NOW={}
def facts(x):                                   # named number columns -> yes/no facts, all from the past only; NaN is 'no'
    o=[];n=[]
    for k,v in x.items():
        v=v.to_numpy(float)
        for c in (-1.5,-1,-.5,0,.5,1,1.5):
            for w,b in (('over',v>c),('under',v<c)):
                m=b[:2000].mean()       # judged on the first years only (found by Donald)
                if .02<m<.98: o.append(b);n.append(f'{k} {w} {c:g}')
    return o,n
def own(p,steps,vol,pre=''):
    l=np.log(p); r=l.diff(); s=r.rolling(vol,min_periods=vol//2).std(); o={}
    for k in steps: o[f'{pre}{k}-step move']=l.diff(k)/(s*np.sqrt(k))
    for k in steps[2:]: o[f'{pre}gap to {k}-step average']=(l-l.rolling(k).mean())/(s*np.sqrt(k)); hi=l.rolling(k).max();lo=l.rolling(k).min(); o[f'{pre}place in {k}-step range']=3*(l-lo)/(hi-lo)-1.5
    o[pre+'wildness now']=np.log(r.rolling(vol//6).std()/s)*2; return o
def daily(pst,outp):
    import run; from material import weekly,outside; from web import web,W
    P=json.load(open(outp)) if outp!='-' else None; f=lambda s:pd.Series(P[s]['close'],pd.to_datetime(P[s]['date'])); M={k:(1+m.r).cumprod() for k,m in run.markets(pst).items()}; curve=run.markets(pst)['US oil'].slope
    for a,s in (('US oil','USO'),('gasoline','UGA')) if P else (): p=M[a]; q=f(s)[p.index[-1]:]; M[a]=pd.concat([p,(q/q.iloc[0]*p.iloc[-1]).iloc[1:]])        # after 2023 the real funds
    days=M['US oil'].index; mats={**weekly(days),**(outside(outp,days) if P else {}),**(web(days) if W else {})}; out={}
    for k,p in M.items():
        x=own(p,(1,2,3,5,10,21,63,126,252),60); x['curve']=(curve/.08).rolling(5).mean().reindex(p.index); o,n=facts(pd.DataFrame(x)); 
        for a,b in mats.items():
            b=b.reindex(p.index).fillna(False).to_numpy(bool)
            if b.mean()>.02: o.append(b);n.append(a)
        for d in range(5): o.append(p.index.dayofweek==d);n.append('Mon Tue Wed Thu Fri'.split()[d])
        for m in range(1,13): o.append(p.index.month==m);n.append(f'month {m}')
        out[k]=(p,o,n)
    return out,{'day':1,'week':5},lambda i:i.year.to_numpy(),1997
def hourly(path):
    D=json.load(open(path)); f=lambda s:pd.Series(D[s]['close'],pd.to_datetime(D[s]['t'],unit='s')); out={}
    for k,s in (('US oil','CL=F'),('Brent','BZ=F')):
        p=f(s).iloc[:-1]; p=p[~p.index.duplicated()]; x=own(p,(1,2,3,6,12,23,46,115,460),230)
        for a in ('HO=F','RB=F','ES=F','DX-Y.NYB','GC=F','HG=F','NG=F','^VIX')+(('BZ=F',) if s=='CL=F' else ('CL=F',)): q=f(a); q=q[~q.index.duplicated()].reindex(p.index,method='ffill'); x.update({u:v for u,v in own(q,(1,3,6,23,115),230,a+' ').items() if 'range' not in u})
        o,n=facts(pd.DataFrame(x))
        for h in range(24): o.append(p.index.hour==h);n.append(f'{h}:00 UTC')
        for d in range(5): o.append(p.index.dayofweek==d);n.append('Mon Tue Wed Thu Fri'.split()[d])
        out[k]=(p,o,n)
    return out,{'hour':1,'day':23,'week':115},lambda i:(i.year*12+i.month).to_numpy(),None
def world(data,HZ,part,first,shift=0,talk=False,deep=False):
    names=None; common=None; res={}; runs=0
    for k,(p,o,n) in data.items(): common=set(n) if common is None else common&set(n)
    names=[n for n in next(iter(data.values()))[2] if n in common]; names0=names; C=len(names); X0={}
    for k,(p,o,n) in data.items(): d=dict(zip(n,o)); b=np.array([d[a] for a in names],np.float32).T; X0[k]=np.roll(b,int(shift*len(b)),0) if shift else b
    for hn,hz in HZ.items():
        Y={};G={}
        for k,(p,_,_) in data.items(): r=p.pct_change().to_numpy(float).copy(); r[0]=0; v=p.to_numpy(float); f=np.full(len(v),np.nan); f[:len(v)-1-hz]=v[1+hz:]/v[1:-hz]-1; Y[k]=f; G[k]=part(p.index)
        parts=np.unique(np.concatenate(list(G.values()))); start=first or parts[0]+12; X=dict(X0); names=list(names0); C=len(names); iu=np.triu(np.ones((C,C),bool)); votes={k:np.full((len(Y[k]),2),np.nan) for k in Y}; last=None
        def learn(y,N,A,Q):                 # only outcomes already known when the next stretch starts
            for k in Y:
                w=np.flatnonzero(G[k]==y); w=w[(w+1+hz<=w.max(initial=0))&~np.isnan(Y[k][w])]
                if len(w): b=X[k][w]; f=np.clip(Y[k][w],-.2,.2).astype(np.float32)[:,None]; N+=b.T@b; A+=b.T@(b*f); Q+=b.T@(b*f*f)
        def score(N,A,Q):
            with np.errstate(all='ignore'): m=A/N; t=m/np.sqrt(np.maximum(Q/N-m*m,1e-12)/N)
            t[(N<max(60,20*hz**.5))|~iu]=0; return t.ravel()
        if deep:                            # round 2: the winners of the first stretch become facts themselves and are paired again
            N=np.zeros((C,C),np.float32);A=N.copy();Q=N.copy()
            for y in parts[parts<start]: learn(y,N,A,Q)
            fl=score(N,A,Q); runs+=C*(C+1)//2*len(Y); z=np.concatenate([np.argpartition(fl,-400)[-400:],np.argpartition(fl,400)[:400]]); X={k:np.hstack([b,b[:,z//C]*b[:,z%C]]) for k,b in X.items()}; names+=[f'({names0[q//C]} + {names0[q%C]})' for q in z]; C=len(names); iu=np.triu(np.ones((C,C),bool))
        N=np.zeros((C,C),np.float32);A=N.copy();Q=N.copy()
        for y in parts:
            if y>=start:
                fl=score(N,A,Q); up=np.argpartition(fl,-TOP)[-TOP:]; dn=np.argpartition(fl,TOP)[:TOP]; last=(up[np.argmax(fl[up])],dn[np.argmin(fl[dn])])
                for k in Y:
                    w=G[k]==y; b=X[k][w]
                    for j,s in enumerate((up,dn)): votes[k][w,j]=(b[:,s//C]*b[:,s%C]).mean(1)
            learn(y,N,A,Q)
        runs+=C*(C+1)//2*len(Y); hit=[];alln=[];money=[];hold=[];gain=[];avoid=[];book=[]
        for k,(p,_,_) in data.items():
            v=votes[k]; ok=~np.isnan(v[:,0]); s=v[:,0]-v[:,1]; f=Y[k]; z=ok&~np.isnan(f); q=pd.Series(np.where(ok,s,np.nan)).expanding(200).quantile(.8).shift(1).to_numpy(); q2=pd.Series(np.where(ok,s,np.nan)).expanding(200).quantile(.2).shift(1).to_numpy(); NOW[(hn,k)]=(p.index[-1],float(s[-1]),float(q2[-1]),float(q[-1])); U=z&(s>q)&(s>0); L=z&(s<q2)&(s<0); hit.append(((f[U]>0).sum(),U.sum(),(f[L]<0).sum(),L.sum(),(f[z]>0).sum(),z.sum())); gain.append((f[U].sum(),-f[L].sum(),f[z].sum()))
            r=p.pct_change().to_numpy(float); pos=pd.Series(U.astype(float)).rolling(hz,min_periods=1).mean().shift(2).fillna(0).to_numpy(); d=np.abs(np.diff(pos,prepend=0)); i=np.flatnonzero(ok)[0]; money.append(np.log1p(pos*r)[i:].sum()-COST*d[i:].sum()); hold.append(np.log1p(r[i:]).sum()); po=1-pd.Series(L.astype(float)).rolling(hz,min_periods=1).mean().shift(2).fillna(0).to_numpy(); do=np.abs(np.diff(po,prepend=0)); g_=pd.Series(np.log1p(po*r)-COST*do,p.index)[i:]; avoid.append(g_.sum()); book.append(pd.DataFrame({'step out':g_,'hold':np.log1p(r[i:])}))
        h=np.sum(hit,0); g=np.sum(gain,0); a=dict(up=h[0]/max(h[1],1),nu=int(h[1]),down=h[2]/max(h[3],1),nd=int(h[3]),base=h[4]/h[5],edge=g[0]/max(h[1],1)-g[2]/h[5],edown=g[1]/max(h[3],1)+g[2]/h[5],money=float(np.exp(np.mean(money))),hold=float(np.exp(np.mean(hold))),avoid=float(np.exp(np.mean(avoid)))); res[hn]=a
        b=book[0]; B=b.groupby(b.index.year).sum(); fall=lambda x:1-np.exp((x.cumsum()-x.cumsum().cummax()).min()); a['fall']=1-float(np.mean([fall(b['step out']) for b in book]))
        if talk and first: print('      US oil only, step out / hold by stretch:',{f'{u}-{v}':f"{np.exp(B.loc[u:v,'step out'].sum()):.2f}x / {np.exp(B.loc[u:v,'hold'].sum()):.2f}x" for u,v in ((1997,2003),(2004,2010),(2011,2017),(2018,2023),(2024,2026))})
        if talk: print(f"      hold but step out on a down call: $1,000 -> {1000*a['avoid']:,.0f} (hold {1000*a['hold']:,.0f}), worst fall {1-a['fall']:.0%} (hold {np.mean([fall(b['hold']) for b in book]):.0%})")
        if talk: print(f"{hn:5} ahead: UP calls right {a['up']:.1%} of {a['nu']:,} (any moment {a['base']:.1%}), DOWN right {a['down']:.1%} of {a['nd']:,} (any moment {1-a['base']:.1%}); extra per up call {a['edge']:+.3%}; $1,000 -> {1000*a['money']:,.0f}, holding {1000*a['hold']:,.0f}\n      best up rule now: {names[last[0]//C]} AND {names[last[0]%C]} | best down rule: {names[last[1]//C]} AND {names[last[1]%C]}",flush=True)
    return res,runs,C
if __name__=='__main__':
    mode=sys.argv[1]; D=daily(sys.argv[2],sys.argv[3]) if mode=='day' else hourly(sys.argv[4]); W=int(sys.argv[5]) if len(sys.argv)>5 else 0; deep=len(sys.argv)>6; t=time.time(); real,runs,C=world(*D,talk=True,deep=deep); print(f'{C} facts, {runs:,} runs in {time.time()-t:.0f} s',flush=True)
    R=[world(*D,shift=(i+1)/(W+1),deep=deep)[0] for i in range(W)]
    for h in real:
        if R: print(h,'beats this share of lucky worlds:',{k:f"{np.mean([r[h][k]<real[h][k] for r in R]):.0%} (typical {np.median([r[h][k] for r in R]):.3f})" for k in ('up','down','edge','edown','money','avoid','fall')})
    if R: print(f'runs with {W} worlds: {runs*(W+1):,}')
