"""Shots at Jeffrey's first weekly count (weekly.py, J2). Practice year 2022 only.   python results/ships/donald/shots.py
The clock moved by days, a placebo (gas carriers), and: is it the direction of the cargoes, or only how busy the ports were?"""
import sys; from pathlib import Path; HERE=Path(__file__).parent; sys.path[:0]=[str(HERE.parent),str(HERE)]
import numpy as np, pandas as pd, io, contextlib
import weekly as W, step0 as z
from visits import gas
E=pd.read_csv(HERE/'eia.csv',parse_dates=['week']).set_index('week')[:'2022-12-31']; E['net_sea']=E.sea-E.exports
def wk(t,shift=0):
    ny=t.dt.tz_localize('UTC').dt.tz_convert('America/New_York').dt.tz_localize(None)-pd.Timedelta(hours=7)+pd.Timedelta(days=shift)
    w=(ny+pd.to_timedelta((4-ny.dt.weekday)%7,'D')).dt.normalize(); w[ny.dt.weekday==4]+=pd.Timedelta(days=7); return w
rng=np.random.default_rng(1); V=slice('2022-02-04','2022-12-23')
def test(s,k,share=.5,n=3000,std=None):
    """s weekly series kbd positive = same sign as official"""
    y=E[k]; a=y.shift(1).rolling(13).mean(); ship=(s-s.shift(1).rolling(13,min_periods=4).mean())[V]; off=(y-a)[V]; ship,off=ship.align(off,join='inner')
    if std: ship=ship/ship.std()*std
    x=share*ship.to_numpy(); o=off.to_numpy(); me=np.abs(x-o).mean(); d=np.mean([np.abs(rng.permutation(x)-o).mean()>me for _ in range(n)])
    return f'{me:4.0f} vs {np.abs(o).mean():4.0f}  corr {np.corrcoef(x,o)[0,1]:+.2f}  beats {d:.1%}'
if __name__=='__main__':
    with contextlib.redirect_stdout(io.StringIO()): c=W.cargoes()
    def ser(c,sh=0): p=c.assign(week=wk(c.t,sh)).pivot_table(index='week',columns='dir',values='bbl',aggfunc='sum').fillna(0)/7; return p
    p=ser(c); print('J2 again: exports',test(p[1],'exports'),'| sea',test(p[-1],'sea'),'| net',test(p[-1]-p[1],'net'))
    print('clock moved by days: '); 
    for sh in range(-5,6): p=ser(c,sh); print(f'{sh:+d}  exports',test(p[1],'exports',n=500),'| sea',test(p[-1],'sea',n=500),'| net',test(p[-1]-p[1],'net',n=500))
    print('placebo: gas carriers leaving, scaled to the same swing')
    d=pd.read_csv(HERE.parent/'tracks_2022.csv.xz',parse_dates=['BaseDateTime']); g=d[gas(d.Length,d.Width)]; z.HOURS=3; L=z.calls(g); q=L.assign(week=wk(L.left)).groupby('week').size()*1.0
    print('  exports',test(q,'exports',std=300),'| net',test(-q,'net',std=400))
    print('all big tankers seen (any direction), distinct ships a week'); o=d[~gas(d.Length,d.Width)]; q=o.assign(week=wk(o.BaseDateTime)).groupby('week').MMSI.nunique()*1.; print('  exports',test(q,'exports',std=300),'| net',test(-q,'net',std=400))
    t=o.assign(week=wk(o.BaseDateTime)).groupby('week').size()*1.; print('sightings a week (receivers)',test(t,'exports',std=300),'| net',test(-t,'net',std=400))
    c['week']=wk(c.t); sight=t
    p=c.pivot_table(index='week',columns='dir',values='bbl',aggfunc='sum').fillna(0)/7
    dev=lambda x:(x-x.shift(1).rolling(13,min_periods=4).mean())[V]; off=lambda k:(E[k]-E[k].shift(1).rolling(13).mean())[V]
    def part(a,b,z):
        r=lambda u:u-np.polyval(np.polyfit(z,u,1),z); return np.corrcoef(r(a),r(b))[0,1]
    for k,s in (('exports',p[1]),('net',p[-1]-p[1])):
        x=pd.concat([dev(s),off(k),dev(sight),dev(p[1]+p[-1])],axis=1).dropna().to_numpy().T
        print('\n'+k,'as it is %.2f | sightings taken out %.2f | all cargoes, no direction: %.2f | direction with total cargo taken out %.2f'%(np.corrcoef(x[0],x[1])[0,1],part(x[0],x[1],x[2]),np.corrcoef(x[3],x[1])[0,1]*(1 if k=='exports' else -1),part(x[0],x[1],x[3])))
    # direction dealt among cargoes, week kept
    def corr(cc,k):
        q=cc.pivot_table(index='week',columns='dir',values='bbl',aggfunc='sum').fillna(0)/7; s=q[1] if k=='exports' else q[-1]-q[1]; x=pd.concat([dev(s),off(k)],axis=1).dropna().to_numpy().T; return np.corrcoef(*x)[0,1]
    for k in ('exports','net'):
        me=corr(c,k); R=[corr(c.assign(dir=rng.permutation(c.dir)),k) for _ in range(500)]; print(k,'real %.2f, directions dealt out among the same cargoes: middle %.2f, best 5%% %.2f, beats %.1f%%'%(me,np.median(R),np.quantile(R,.95),100*np.mean(np.array(R)<me)))
    for name,q in (('typed only',c[c.typed]),('berth guess only',c[~c.typed]),('Gulf',c[(c.lat<31)&(c.lon<-87)]),('without Corpus',c[~((c.lat<28.2)&(c.lon<-96.5))]),('Corpus only',c[(c.lat<28.2)&(c.lon<-96.5)])):
        print(f'{name:18} {len(q):5} cargoes  exports {corr(q,"exports"):+.2f}  net {corr(q,"net"):+.2f}')
