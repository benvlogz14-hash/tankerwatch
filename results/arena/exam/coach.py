import sys,json; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from tankerwatch.research.arena import *
from tankerwatch.research import stocks as K
S='/tmp/claude-0/s/474386326014/scratchpad/'; w=K.features(pd.read_csv('results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0).sort_index())
R={n:load_rule(S+f'don2/results/arena/donald/round2/{n}.py') for n in ('calm_down_days','news_reaction_slow','trend_switch_cost_calm')}; R['tight_two_of3 (mine)']=load_rule(S+'arena2/rules/tight_two_of3.py')
M={}
for m in ('heating','gasoline','natgas'):
    x=pd.read_csv(S+f'vault/{m}.csv',parse_dates=['Date'],index_col=0); M[m]=(x.join(K.on_days(w,x.index)),1000)
c=pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0).Price; end=c.index[-1]
for m,f in (('US oil 2024-26','wti-daily'),('Brent 2024-26','brent-daily')):
    p=pd.read_csv(f'results/blind/{f}.csv',parse_dates=['Date'],index_col=0).Price; p=p[p>0]
    if 'US' in m: q=p[end:]; p=pd.concat([c,q.iloc[1:]/q.iloc[0]*c.iloc[-1]])
    x=pd.DataFrame({'price':p/p.iloc[0]*100,'gap':np.nan}); M[m]=(x.join(K.on_days(w,x.index)),int((x.index<=end).sum()))
# The coach: learns after every 10-day test. Design fixed before running. Main result: the average of four learning speeds.
import glob
from concurrent.futures import ProcessPoolExecutor
files=[S+f'arena/rules/{n}.py' for n in 'roll_either_fast roll_rank_floor_easing storage_glut_floor flow_ens_avg flow_refM_or trend_vote_floor trend_thirds_floor risk_floor risk_crash60 blend_smooth blend_floor_vol'.split()]+[S+f'arena2/rules/{n}.py' for n in ('fresh_twofloor','tight_two_of3','steady_five_ramp_f10')]+sorted(glob.glob(S+'don1/results/arena/donald/round1/*.py'))+sorted(glob.glob(S+'don2/results/arena/donald/round2/*.py'))
STEP,SPEEDS=10,(1,3,10,30); sh=lambda v:float(v.mean()/(v.std()+1e-12)*252**.5)
o=pd.read_csv(S+'vault/all.csv',index_col=0); o.index=c.index; M={'crude to 2024 (rules had studied most of it)':(o,750),**M}
def coach(W,ret,a):
    L=np.log1p(np.maximum(daily(W,ret),-.99)); n=len(ret); out=np.zeros(n)
    for t in range(a,n,STEP):
        past=L[max(t-500,0):t-1]; s=past.sum(0); vol=past.std()*np.sqrt(len(past))+1e-9
        for k in SPEEDS:
            q=np.exp(np.clip(k*(s-s.max())/vol,-50,0)); out[t:t+STEP]+=W[t:t+STEP]@(q/q.sum())/len(SPEEDS)
    return daily(out,ret)[a:]
def prep(m):
    d,a=M[m]; e=d.reset_index(drop=True); W=np.column_stack([wishes(load_rule(f),e) for f in files]+[np.ones(len(e)),np.zeros(len(e))]); p=e.price.to_numpy(float); return m,W,np.append(0,p[1:]/p[:-1]-1),a
def luck(x):
    P,seed=x; rng=np.random.default_rng(seed); u=rng.uniform(.05,.95); r=[]
    for m,W,ret,a in P: r.append(sh(coach(np.roll(W,int(u*len(W)),0),ret,a)))
    return r
if __name__=='__main__':
    with ProcessPoolExecutor(4) as ex:
        P=list(ex.map(prep,M)); lk=np.array(list(ex.map(luck,[(P,i) for i in range(300)],chunksize=5))); me=[]; T=0
        print(f"{'':46}tests wins hold  $10->   hold steady hold  fall hold  luck")
        for i,(m,W,ret,a) in enumerate(P):
            v=coach(W,ret,a); h=daily(np.ones(len(ret)),ret)[a:]; k=len(v)//STEP; T+=k; per,ph=(np.prod(1+q[:k*STEP].reshape(k,STEP),1)-1 for q in (v,h)); f=lambda x:(1-np.cumprod(1+x)/np.maximum.accumulate(np.cumprod(1+x))).max(); me.append(sh(v))
            print(f"{m:46}{k:5} {np.mean(per>0):4.0%} {np.mean(ph>0):4.0%}{10*np.prod(1+v):8.2f}{10*np.prod(1+h):7.2f}{sh(v):7.2f}{sh(h):5.2f}{f(v):6.0%}{f(h):5.0%}{np.mean(sh(v)>lk[:,i]):6.0%}")
        print('rules in the pool',len(files)+2,'tests traded',T,'rule-tests learned from',T*(len(files)+2),'plus luck copies',T*300); me=np.array(me); print('unseen markets together: luck %.0f%%'%(100*np.mean(me[1:].mean()>lk[:,1:].mean(1))))
