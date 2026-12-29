import sys; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from tankerwatch.research.arena import *
S='/tmp/claude-0/s/474386326014/scratchpad/'; d=pd.read_csv(S+'vault/all.csv',index_col=0).iloc[:7660]; p=d.price.to_numpy(); ret=np.append(0,p[1:]/p[:-1]-1); N=len(d); f5=pd.Series(p).shift(-21)/pd.Series(p)-1
print('signal: average next-21-day oil fund move when on / off, practice days vs unseen days')
sig={'gap<0':d.gap<0,'gap easing 60d':d.gap.rolling(10).mean()<d.gap.rolling(10).mean().shift(60),'price>120d avg':d.price>d.price.rolling(120).mean(),'price>250d ago':d.price>d.price.shift(250),'refining 40d>0':d['refining:month'].rolling(40).mean()>0,'crude level<0':d['crude_stock:level']<0}
for k,s in sig.items():
    o=[]
    for a,b in ((750,5904),(5904,7660)):
        x,y=f5[a:b],s[a:b]; o.append(f"{x[y].mean():+.1%}/{x[~y].mean():+.1%} on {y.mean():.0%}")
    print(f"{k:18}",' | '.join(o))
names='roll_either_fast roll_rank_floor_easing storage_glut_floor flow_ens_avg flow_refM_or trend_vote_floor trend_thirds_floor risk_floor risk_crash60 blend_smooth blend_floor_vol'.split()
print('\nunseen days: money from days in oil, trading cost, best possible month-by-month');
for n in names:
    w=wishes(load_rule(S+f'arena/rules/{n}.py'),d); v=daily(w,ret); free=np.append([0,0],w[:-2])*ret; a=5904; print(f"{n:24} before costs {np.prod(1+free[a:])*10:6.2f} after {np.prod(1+v[a:])*10:6.2f} turnover/yr {np.abs(np.diff(w[a:])).sum()/7:5.1f}")
g=ret[5904+56:].reshape(100,17); m=np.prod(1+g,1)-1; print('holding wins',(m>0).sum(),'avg win',m[m>0].mean(),'avg loss',m[m<0].mean())
