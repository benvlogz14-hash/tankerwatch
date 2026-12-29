"""Eleven million runs that learn. Every mix of entry, stop-loss, trailing stop, take-profit, longest stay, size and pause, on four oil markets.
Learning: at each New Year pick what did best in ALL PAST years, trade it blind for the next year, add that year to the past, repeat. Only blind years count.
Long only, decided at the close, traded a day later, 0.15 % a side. python run.py PYSYSTEMTRADE_DIR OUT [worlds]   worlds>0: same on mixed-up prices (blocks of 20 days, one order for all markets)."""
import sys,os,itertools,time,numpy as np,pandas as pd; H=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,H+'/../curve_world')
from world import load
from numba import njit,prange
Y0,Y1=1987,2023; ROOT=H+'/../../../..'
def markets(d):
    p=pd.read_csv(ROOT+'/results/blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0).Price; g=pd.read_csv(H+'/../library/curve.csv',parse_dates=['Date'],index_col=0).gap
    M={'US oil':pd.DataFrame({'r':p.pct_change(),'slope':12*g.reindex(p.index)}).ffill().fillna(0)}
    for n,s in (('gas oil','GASOIL'),('heating oil','HEATOIL'),('gasoline','GASOILINE')): M[n]=load(d,s)
    return {k:v[(v.index>='1985')&(v.index<f'{Y1+1}')] for k,v in M.items()}
def mix(M,seed):
    rng=np.random.default_rng([77,seed]); days=pd.DatetimeIndex(sorted(set().union(*[m.index for m in M.values()]))); T=len(days); o=np.concatenate([np.arange(a,min(a+20,T)) for a in rng.permutation(np.arange(0,T,20))]); out={}
    for k,m in M.items(): m=m.copy(); r=m.r.reindex(days).fillna(0).to_numpy()[o]; m['r']=r[days.isin(m.index)]; out[k]=m          # returns move, the curve stays: any link between them is luck
    return out
CURVE=[('none',0,9)]+[(f'curve {a}-day under {b:+.0%}',a,b) for a in (1,5,20) for b in (-.06,-.02,0.,.02,.06)]
TREND=['none','above 20-day','above 50-day','above 100-day','above 200-day','up 3 months','up 6 months','up 12 months']; CALM=[('any',9.),('swings under normal',1.),('under 1.5x',1.5),('under 2x',2.)]
STOP=[1.,.03,.05,.08,.12,.2]; TRAIL=[1.,.05,.1,.15,.25]; TAKE=[9.,.03,.05,.1,.2,.4]; STAY=[9999,5,20,60,120]; SIZE=['full','smaller when wild']; PAUSE=[5,20]
AX=dict(curve=[c[0] for c in CURVE],trend=TREND,calm=[c[0] for c in CALM],stop=STOP,trail=TRAIL,take=TAKE,stay=STAY,size=SIZE,pause=PAUSE); SH=tuple(len(v) for v in AX.values()); N=int(np.prod(SH))
def prep(m):
    r=m.r.to_numpy(float); p=pd.Series(np.cumprod(1+r),m.index); A=np.ones((len(CURVE),len(p)),bool); B=np.ones((len(TREND),len(p)),bool)
    for i,(_,a,b) in enumerate(CURVE[1:],1): A[i]=(m.slope.rolling(a).mean()<b).to_numpy()
    for i,n in enumerate((20,50,100,200),1): B[i]=(p>p.rolling(n).mean()).to_numpy()
    for i,n in enumerate((63,126,252),5): B[i]=(p>p.shift(n)).to_numpy()
    v=pd.Series(r).rolling(20).std(); u=pd.Series(r).expanding(120).std(); q=(v/u).fillna(1).to_numpy(); C=np.array([q<c for _,c in CALM]); return r,p.to_numpy(),A,B,C,np.clip(1/np.maximum(q,.01),0,1),m.index.year.to_numpy()-Y0
@njit(parallel=True,fastmath=True,cache=True)
def sim(r,p,A,B,C,size,yr,STOP,TRAIL,TAKE,STAY,PAUSE,shape,out,cost):
    nA,nB,nC,nS,nT,nK,nH,nZ,nP=shape; inner=nS*nT*nK*nH*nZ*nP; T=len(r); NY=out.shape[1]
    for e in prange(nA*nB*nC):
        a=e//(nB*nC); b=(e//nC)%nB; c=e%nC; sig=A[a]&B[b]&C[c]
        for x in range(inner):
            y=x; pa=PAUSE[y%nP]; y//=nP; z=y%nZ; y//=nZ; mh=STAY[y%nH]; y//=nH; tk=TAKE[y%nK]; y//=nK; tr=TRAIL[y%nT]; y//=nT; sl=STOP[y]
            h=0.;want=0.;ent=0.;top=0.;age=0;cool=0;k=e*inner+x
            for t in range(T):
                d=h*r[t]; g=d-.5*d*d+d*d*d/3
                if want!=h:
                    g-=cost*abs(want-h)
                    if h==0.: ent=p[t];top=p[t];age=0
                    h=want
                q=yr[t]
                if g!=0. and q>=0 and q<NY: out[k,q]+=g
                if h>0.:
                    age+=1
                    if p[t]>top: top=p[t]
                    if not sig[t]: want=0.
                    elif p[t]<ent*(1-sl) or p[t]<top*(1-tr) or p[t]>ent*(1+tk) or age>=mh: want=0.;cool=pa
                elif cool>0: cool-=1
                elif sig[t]: want=size[t] if z==1 else 1.
def name(k):
    i=np.unravel_index(k,SH); return {a:(v[j] if a not in ('stop','trail','take') else ('none' if j==0 else f'{v[j]:.0%}')) for (a,v),j in zip(AX.items(),i)}
def everything(M):
    tot=None; cnt=np.zeros(Y1-Y0+1)
    for k,m in M.items():
        o=np.zeros((N,Y1-Y0+1),np.float32); P=prep(m); sim(*P,np.array(STOP),np.array(TRAIL),np.array(TAKE),np.array(STAY),np.array(PAUSE),SH,o,.0015); has=np.array([(P[6]==y).sum()>150 for y in range(Y1-Y0+1)]); o*=has; cnt+=has; tot=o if tot is None else np.add(tot,o,out=tot)
    return tot/np.maximum(cnt,1).astype(np.float32),cnt
def hold(M):
    h=pd.concat([np.log1p(m.r.groupby(m.index.year).apply(lambda x:np.prod(1+x)-1)) for m in M.values()],axis=1); n=pd.concat([m.r.groupby(m.index.year).size() for m in M.values()],axis=1); return h.where(n>150).mean(axis=1).loc[Y0:Y1].to_numpy()
def steady(c1,c2,n): m=c1/n; return m/np.sqrt(np.maximum(c2/n-m*m,1e-4)+.0025)         # yearly mean over spread; the .0025 keeps rules that hardly trade from looking perfect
def smooth(s):                                       # a rule is as good as its neighbourhood: average over nearby stops, trails, takes, stays
    s=s.reshape(SH)
    for ax in (3,4,5,6): s=np.moveaxis(s,ax,0); z=s.copy(); z[1:]+=s[:-1]; z[:-1]+=s[1:]; w=np.full(len(s),3.,np.float32); w[0]=w[-1]=2; s=np.moveaxis(z/w.reshape(-1,*[1]*8),0,ax)
    return s.reshape(-1)
def learn(X,first=10):
    c1=X[:,:first].sum(1); c2=(X[:,:first]**2).sum(1); one=[];many=[];who=[]
    for y in range(first,X.shape[1]):
        s=smooth(steady(c1,c2,y)); k=int(s.argmax()); top=np.argpartition(s,-1000)[-1000:]; one.append(X[k,y]); many.append(np.log(np.mean(np.exp(X[top,y])))); who.append(k); c1+=X[:,y]; c2+=X[:,y]**2
    return np.array(one),np.array(many),who
def say(n,x,h): d=np.exp(np.cumsum(x)); print(f"{n:34} $1,000 -> {1000*d[-1]:8,.0f}  years won {np.mean(x>0):4.0%}  worst year {np.expm1(x.min()):5.0%}  steady {x.mean()/x.std():5.2f}  beats holding in {np.mean(x>h):4.0%} of years",flush=True)
if __name__=='__main__':
    M=markets(sys.argv[1]); W=int(sys.argv[3]) if len(sys.argv)>3 else 0; F=10; out=sys.argv[2]
    if not W:
        t=time.time(); X,cnt=everything(M); h=hold(M); print(f"{N:,} rules x {len(M)} markets = {N*len(M):,} runs in {time.time()-t:.0f} s; markets per year {cnt.astype(int).tolist()}"); print('blind years',Y0+F,'to',Y1)
        one,many,who=learn(X,F); say('just holding',h[F:],h[F:]); say('learner, its best rule each year',one,h[F:]); say('learner, average of its best 1000',many,h[F:]); base=np.ravel_multi_index((AX['curve'].index('curve 1-day under +0%'),0,0,0,0,0,0,0,0),SH); say('plain curve rule, no learning',X[base][F:],h[F:])
        print('last pick:',name(who[-1])); print('picks:',[(Y0+F+i,name(k)['curve'],name(k)['trend'],name(k)['stop'],name(k)['take']) for i,k in enumerate(who) if i%4==0])
        a,b=X[:,:F+9].mean(1),X[:,F+9:].mean(1); print(f"do good rules stay good? link between {Y0}-{Y0+F+8} and later years: {np.corrcoef(a,b)[0,1]:+.2f}")
        s=steady(X.sum(1),(X**2).sum(1),X.shape[1]).reshape(SH); g=X.mean(1).reshape(SH); wy=X.min(1).reshape(SH); wn=(X>0).mean(1).reshape(SH); print('\nWHAT EACH PART DOES, averaged over all other choices: yearly result / steadiness / worst year / years won')
        for i,(n,v) in enumerate(AX.items()):
            ax=tuple(j for j in range(9) if j!=i); f=lambda z:z.mean(axis=ax,dtype=np.float64)
            for q,(c,d,e,w) in enumerate(zip(f(g),f(s),f(wy),f(wn))): print(f"  {n:6} {str(v[q] if n not in ('stop','trail','take') else ('none' if q==0 else format(v[q],'.0%'))):28}{np.expm1(c):+7.1%}{d:7.2f}{np.expm1(e):7.0%}{w:6.0%}")
        np.savez(out+'/ten.npz',one=one,many=many,h=h[F:])
    else:
        R=[]
        for w in range(W):
            m=mix(M,w); X,_=everything(m); one,many,_=learn(X,F); base=np.ravel_multi_index((AX['curve'].index('curve 1-day under +0%'),0,0,0,0,0,0,0,0),SH); hh=hold(m)[F:]; R.append([one.mean()/one.std(),many.mean()/many.std(),(one-hh).mean(),(many-hh).mean()]); print('mixed world',w,np.round(R[-1],3),flush=True)
        z=np.load(out+'/ten.npz'); real=[z['one'].mean()/z['one'].std(),z['many'].mean()/z['many'].std(),(z['one']-z['h']).mean(),(z['many']-z['h']).mean()]; print('real',np.round(real,3),'beats this share of lucky worlds',np.mean(np.array(R)<np.array(real),0))
