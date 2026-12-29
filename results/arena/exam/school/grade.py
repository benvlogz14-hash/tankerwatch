"""Exam for the school. python results/arena/exam/school/grade.py RULE.py   (from the repository root)"""
import sys; sys.path.insert(0,'.')
import pandas as pd,numpy as np
from tankerwatch.research.arena import load_rule,wishes,peeks
from tankerwatch.research.learner import daily
def judge(rule,markets,start,tests,copies=1000,seed=5):
    """markets: name -> frame with a shared calendar; start: name -> first graded row."""
    Z,Q={},{}
    for m,d in markets.items():
        e=d.reset_index(drop=True); w=wishes(rule,e); assert not peeks(rule,e,w); p=e.price.to_numpy(float); a=start[m]
        Z[m]=pd.Series(w,d.index).iloc[a-2:]; Q[m]=pd.Series(np.append(0,p[1:]/p[:-1]-1),d.index).iloc[a-2:]
    cal=sorted(set().union(*[z.index for z in Z.values()])); z=pd.DataFrame(Z).reindex(cal).ffill().bfill(); q=pd.DataFrame(Q).reindex(cal).fillna(0); z,q=z.to_numpy(),q.to_numpy()
    run=lambda x:np.column_stack([daily(x[:,i],q[:,i]) for i in range(q.shape[1])]); sh=lambda v:v.mean(0)/(v.std(0)+1e-12)*252**.5
    v,h=run(z)[2:],q[2:]; rng=np.random.default_rng(seed); lk=np.array([sh(run(np.roll(z,s,0))[2:]).mean() for s in rng.integers(20,len(z)-20,copies)])
    k=len(v)//tests; win=lambda x:(np.prod(1+x[-k*tests:].reshape(tests,k,-1),1)>1).mean(0)*100; fall=lambda x:(1-np.cumprod(1+x,0)/np.maximum.accumulate(np.cumprod(1+x,0),0)).max(0)
    t=pd.DataFrame({'wins':win(v),'hold wins':win(h),'steady':sh(v),'hold steady':sh(h),'fall':fall(v)*100,'hold fall':fall(h)*100,'$10':10*np.prod(1+v,0),'hold $10':10*np.prod(1+h,0)},index=list(markets)); t.loc['AVERAGE']=t.mean()
    return t.round(2),float((sh(v).mean()>lk).mean()),k
if __name__=='__main__':
    r=load_rule(sys.argv[1]); M={m:pd.read_csv(f'results/arena/school/{m}.csv',index_col=0) for m in 'ABCD'}
    t,l,k=judge(r,M,{m:int((d.index<=4500).sum()) for m,d in M.items()},25); print("DONALD'S SHUT DAYS\n",t.to_string(),f"\nstrict luck {l:.0%}, {k} days a test\n")
    o=pd.read_csv('results/arena/exam/school/spots.csv',parse_dates=['Date'],index_col=0); names=['propane','jet Gulf','diesel Gulf','diesel NY','diesel LA','gasoline Gulf','gasoline NY','gasoline LA','heating oil NY']
    M={n:o[c].dropna().to_frame('price').assign(gap=0.0) for n,c in zip(names,o.columns)}
    for tests in (100,25):
        t,l,k=judge(r,M,{m:int((d.index<'2017-01-01').sum()) for m,d in M.items()},tests); print(f"EXAM 2017 to now, {tests} tests of {k} days\n",t.to_string() if tests==100 else t.loc[['AVERAGE'],['wins','hold wins']].to_string(),f"\nstrict luck {l:.0%}\n")
