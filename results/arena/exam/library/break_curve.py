"""Try to break 'own oil only when the futures curve pays you', 1986 to April 2024. python break_curve.py long.json"""
import sys; sys.argv=[sys.argv[0],sys.argv[1]]
import test
from test import *
q=pd.read_csv('../../../blind/wti-fund-like.csv',parse_dates=['Date'],index_col=0).Price; r=q.pct_change().fillna(0).to_numpy(); gap=pd.read_csv('curve.csv',parse_dates=['Date'],index_col=0).gap.reindex(q.index).ffill(); k=np.asarray(q.index>='1986-06')
W={'just holding':q*0+1.,'curve, daily':f(gap<0),'curve, month end':month(f(gap<0)),'curve, 5-day average':f(gap.rolling(5).mean()<0),'curve, 20-day average':f(gap.rolling(20).mean()<0),'curve, line at +0.5%':f(gap<.005),'curve, line at -0.5%':f(gap<-.005),'curve, seen 3 days later':f(gap<0).shift(3).fillna(0),'new 55-day high':channel(q,55,20)}
print('1986 to April 2024: $1,000 becomes / worst fall / steady / months won / years won / in oil / trades / beats luck (1000 shifted copies)'); rng=np.random.default_rng(8); sh=rng.integers(120,k.sum()-120,1000)
for n,w in W.items():
    w=w.to_numpy(float); x=run(w,r)[k]; e,d,s,m,y=stats(x,np.roll(w,2)[k]>0); wk,rk=w[k],r[k]; l=np.array([np.prod(1+run(np.roll(wk,int(z)),rk)) for z in sh]); t=int((np.diff(wk)>0).sum())
    print(f"{n:26}{1000*e:10,.0f}{d:7.0%}{s:7.2f}{m:6.0%}{y:6.0%}{wk.mean():6.0%}{t:6}{'' if n=='just holding' else f'{(l<e).mean():7.1%}'}")
a=pd.Series(r[k],q.index[k]); on=np.roll(W['curve, daily'].to_numpy(),2)[k]>0; print(f"average year while the curve pays you {252*a[on].mean():+.0%}, while it costs you {252*a[~on].mean():+.0%}")
print('by five years, curve daily / holding:',{int(y):f"{np.prod(1+v)-1:+.0%} / {np.prod(1+a[v.index])-1:+.0%}" for y,v in pd.Series(run(W['curve, daily'].to_numpy(),r)[k],q.index[k]).groupby(q.index[k].year//5*5)})
for c in (.003,.005): test.C=c; print(f'cost {c:.1%}:',{n:round(1000*float(np.prod(1+test.run(W[n].to_numpy(float),r)[k]))) for n in ('curve, daily','curve, month end','curve, 20-day average')})
