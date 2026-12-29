import sys,json; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np
from concurrent.futures import ProcessPoolExecutor
from tankerwatch.research import stocks as K, evolve as E
S='/tmp/claude-0/s/474386326014/scratchpad/'; w=K.features(pd.read_csv('results/blind/eia-weekly.csv',parse_dates=['Date'],index_col=0).sort_index())
o=pd.read_csv(S+'vault/all.csv'); o.index=pd.read_csv('results/blind/wti-fund-like.csv',parse_dates=['Date']).Date; F={'crude':o.drop(columns='day')}
for m in ('heating','gasoline','natgas'):
    x=pd.read_csv(S+f'vault/{m}.csv',parse_dates=['Date'],index_col=0); F[m]=x.join(K.on_days(w,x.index))
def one(a):
    v,n,d=E.breed(F,*a); return a,v,n,d
def st(v):
    r=v.to_numpy(); k=len(r)//100; per=np.prod(1+r[-100*k:].reshape(100,k),1)-1; q=np.cumprod(1+r); y=(1+v).groupby(v.index.year).prod()-1
    return dict(ten=10*q[-1],steady=r.mean()/(r.std()+1e-12)*252**.5,fall=(1-q/np.maximum.accumulate(q)).max(),win=int((per>0).sum()),p20=int((per>=.2).sum()),years=f"{(y>0).sum()}/{len(y)}",fifty=50*per.sum())
if __name__=='__main__':
    jobs=[(s,False) for s in range(4)]+[(100+s,True) for s in range(int(sys.argv[1]))]
    with ProcessPoolExecutor(4) as ex: res=list(ex.map(one,jobs))
    tot=sum(r[2] for r in res); print('rules bred and tested',tot,'of them real',sum(r[2] for r in res if not r[0][1]))
    real=[r for r in res if not r[0][1]]; bad=[r for r in res if r[0][1]]; out={}
    for f in F:
        p=F[f].price; h=p.pct_change().fillna(0); h=h[h.index.year>=1995]; m=pd.concat([r[1][f] for r in real],axis=1).mean(axis=1); a,b=st(m),st(h); lk=np.mean([a['steady']>st(r[1][f])['steady'] for r in bad]); out[f]=dict(bred=a,holding=b,beats_luck=lk)
        for n,z in (('bred',a),('hold',b)): print(f"{f:9}{n} wins {z['win']:3} 20%+ {z['p20']:3} $10->{z['ten']:8.2f} steady {z['steady']:5.2f} fall {z['fall']:4.0%} years {z['years']} $50s {z['fifty']:6.0f}",f"luck {lk:.0%}" if n=='bred' else '')
        if f=='crude':
            for a0,a1 in ((1995,2009),(2010,2016),(2017,2024)): print('    ',a0,a1,*[f"{n} {np.prod(1+z[(z.index.year>=a0)&(z.index.year<=a1)])*10:.2f}" for n,z in (('bred',m),('hold',h))])
            print('     seeds',[round(st(r[1][f])['ten'],1) for r in real])
    for d in real[0][3][::5]+real[0][3][-1:]: print(d['year'],round(d['best_on_the_past'],2),d['used_most'])
    json.dump(dict(summary=out,tested=tot,diary=real[0][3]),open(S+'vault/evolve.json','w'),default=float)
