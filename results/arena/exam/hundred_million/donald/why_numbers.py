"""Numbers behind WHY.md. python why_numbers.py PYSYSTEMTRADE_DIR"""
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__))+'/../../ten_million'); import numpy as np,pandas as pd,run as J
F=10; A=lambda *x:tuple(map(np.array,x)); PARTS=(*A(J.STOP,J.TRAIL,J.TAKE,J.STAY,J.PAUSE),J.SH); M=J.markets(sys.argv[1])
def tab(c):
    t=0
    for m in M.values(): o=np.zeros((J.N,J.Y1-J.Y0+1),np.float32); J.sim(*J.prep(m),*PARTS,o,c); t=t+o/4
    return t
X=tab(.0015); one,many,who=J.learn(X,F); h=J.hold(M)[F:]; base=np.ravel_multi_index((J.AX['curve'].index('curve 1-day under +0%'),*[0]*8),J.SH); cu=X[base][F:]; Z=tab(0.); z=np.array([Z[k,F+i] for i,k in enumerate(who)])
up=h>0; print('up years',up.sum(),'down',(~up).sum())
for n,x in (('hold',h),('learner',one),('best1000',many),('curve',cu)): print(n,'avg up year %.0f%% avg down year %.0f%%'%(100*np.expm1(x[up].mean()),100*np.expm1(x[~up].mean())),'total',round(1000*np.exp(x.sum())))
print('costs a year learner %.1f%%'%(100*(z-one).mean()),'curve %.1f%%'%(100*(Z[base][F:]-cu).mean()),'without cost learner',round(1000*np.exp(z.sum())))
s=np.sort(h)[::-1]; print('hold by year',dict(zip(range(1997,2024),np.expm1(h).round(2)))); print('without best 3 years',round(1000*np.exp(s[3:].sum())),'without worst 3',round(1000*np.exp(s[:-3].sum())))
r=pd.concat([m.r for m in M.values()],axis=1).mean(axis=1)['1997':'2023'].fillna(0); l=np.log1p(r); q=np.sort(l)[::-1]; print('days',len(l),'all',round(1000*np.exp(l.sum())),'without best 20 days',round(1000*np.exp(q[20:].sum())),'without worst 20',round(1000*np.exp(q[:-20].sum())))
print('yearly swing',l.std()*252**.5,'mean',l.mean()*252); e=l.mean()/l.std()*252**.5; print('steadiness',e)
# do big days cluster: best 20 days within 10 days of a worst-20 day
b=l.nlargest(20).index;w=l.nsmallest(20).index; print('best days within 10 trading days of a worst day',sum(min(abs(l.index.get_loc(x)-l.index.get_loc(y)) for y in w)<=10 for x in b))
v=l.rolling(20).std().shift(2); hi=v>v.expanding(250).median(); print('calm days: yearly mean %.2f swing %.2f | wild: %.2f %.2f'%(l[~hi].mean()*252,l[~hi].std()*252**.5,l[hi].mean()*252,l[hi].std()*252**.5))
# years needed to prove an edge
for ed in (.3,.5,1): print('steadiness edge',ed,'years needed for 2 sigma',round((2/ed)**2,1))
