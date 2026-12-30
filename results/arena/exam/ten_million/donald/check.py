"""Donald's check of the ten million learning runs. python check.py PYSYSTEMTRADE_DIR            the checks (about 3 minutes)
                                              python check.py PYSYSTEMTRADE_DIR worlds 40  mixed-up worlds (over a minute each), one line per world into worlds.txt"""
import sys,os; H=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,os.path.dirname(H))
import numpy as np,pandas as pd
import run as J
F=10; A=lambda *x:tuple(map(np.array,x)); PARTS=(*A(J.STOP,J.TRAIL,J.TAKE,J.STAY,J.PAUSE),J.SH)
def table(m): o=np.zeros((J.N,J.Y1-J.Y0+1),np.float32); J.sim(*J.prep(m),*PARTS,o,.0015); return o
def yearly(m): return np.log1p(m.r.groupby(m.index.year).apply(lambda x:np.prod(1+x)-1)).loc[J.Y0:J.Y1].to_numpy()
base=np.ravel_multi_index((J.AX['curve'].index('curve 1-day under +0%'),*[0]*8),J.SH); st=lambda x:x.mean()/x.std(); link=lambda X:np.corrcoef(X[:,:F+9].mean(1),X[:,F+9:].mean(1))[0,1]
if len(sys.argv)>2:
    M=J.markets(sys.argv[1])
    for w in range(int(sys.argv[3])):
        m=J.mix(M,1000+w); X,_=J.everything(m); one,many,_=J.learn(X,F); h=J.hold(m)[F:]; open(H+'/worlds.txt','a').write(' '.join(f'{v:.4f}' for v in (st(one),st(many),st(h),(one-h).mean(),(many-h).mean(),link(X),st(X[base][F:])))+'\n')
    sys.exit()
M=J.markets(sys.argv[1]); T={k:table(m) for k,m in M.items()}; X=sum(T.values())/4; h=J.hold(M); one,many,who=J.learn(X,F)
print('1. SAME RESULT:',f'learner {1000*np.exp(one.sum()):,.0f}, holding {1000*np.exp(h[F:].sum()):,.0f}')
m=M['US oil'].copy(); cut=m.index<'2005'; rng=np.random.default_rng(1); m.loc[~cut,'r']=rng.normal(0,.03,(~cut).sum()); m.loc[~cut,'slope']=rng.normal(0,.3,(~cut).sum()); Z=table(m); y=2005-J.Y0; d=np.abs(Z-T['US oil']); print(f'2. PEEKING. New made-up prices from 2005 on: largest change in any result before 2005 {d[:,:y].max():.6f}, after {d[:,y:].max():.2f}'); del Z,d
print('3. REAL MONEY SPLIT OVER 4 MARKETS. The table averages the logs of the four markets, which punishes whoever swings more. A real pot, split evenly each New Year:')
hm=np.array([yearly(m) for m in M.values()]); pot=lambda L:np.log(np.mean(np.exp(L),0)); one4=np.array([[T[k][w,F+i] for i,w in enumerate(who)] for k in M]); show=lambda n,x,hh:print(f"   {n:34} $1,000 -> {1000*np.exp(x.sum()):7,.0f}, years won {np.mean(x>0):.0%}, worst year {np.expm1(x.min()):.0%}, steady {st(x):.2f}, beats holding in {np.mean(x>hh):.0%} of years")
hp=pot(hm)[F:]; show('just holding',hp,hp); show('learner, best rule',pot(one4),hp); show('plain curve rule',pot(np.array([T[k][base] for k in M]))[F:],hp)
print('4. DOES IT HANG ON THE LEARNER\'S OWN SETTINGS? $1,000 becomes / steady')
s=5; print(f"   counted from 2002 instead of 1997: best {1000*np.exp(one[s:].sum()):,.0f} / {st(one[s:]):.2f}, best 1000 {1000*np.exp(many[s:].sum()):,.0f} / {st(many[s:]):.2f}, holding {1000*np.exp(h[F+s:].sum()):,.0f} / {st(h[F+s:]):.2f}")
o=J.smooth; J.smooth=lambda s:s; a,b,_=J.learn(X,F); print(f"   without smoothing: best {1000*np.exp(a.sum()):,.0f} / {st(a):.2f}, best 1000 {1000*np.exp(b.sum()):,.0f} / {st(b):.2f}"); J.smooth=o
o=J.steady; J.steady=lambda c1,c2,n:c1/n; a,b,_=J.learn(X,F); print(f"   picks by money, not steadiness: best {1000*np.exp(a.sum()):,.0f} / {st(a):.2f}, best 1000 {1000*np.exp(b.sum()):,.0f} / {st(b):.2f}"); J.steady=o
al=X[:,F:]; e=al.mean(1)/al.std(1).clip(1e-9); print(f"   a rule picked blindly from the menu: middle one {1000*np.exp(np.median(al.sum(1))):,.0f} / {np.median(e):.2f}; the learner is steadier than {np.mean(e<st(one)):.0%} of all rules and makes more than {np.mean(al.sum(1)<one.sum()):.0%}")
print('5. HOW MANY RULES ARE REALLY DIFFERENT?',f"{len(np.unique((X@rng.normal(0,1,X.shape[1])).round(5))):,} different results out of {J.N:,} rules")
g=one-h[F:]; bs=np.array([rng.choice(g,len(g)).mean() for _ in range(20000)]); print(f"6. LEARNER MINUS HOLDING: {g.mean():+.3f} a year, 95 % range {np.quantile(bs,.025):+.2f} to {np.quantile(bs,.975):+.2f}; by half: 1997-2010 {g[:14].mean():+.3f}, 2011-2023 {g[14:].mean():+.3f}")
f=H+'/worlds.txt'
if os.path.exists(f):
    W=np.loadtxt(f); r=np.array([st(one),st(many),st(h[F:]),(one-h[F:]).mean(),(many-h[F:]).mean(),link(X),st(X[base][F:])]); print(f'7. {len(W)} MIXED-UP WORLDS. Real / middle world / share of worlds the real one beats')
    for i,n in enumerate(('learner steadiness','best 1000 steadiness','holding steadiness','learner minus holding','best 1000 minus holding','good rules stay good (link)','plain curve rule steadiness')): print(f'   {n:30}{r[i]:+.2f} / {np.median(W[:,i]):+.2f} / {np.mean(W[:,i]<r[i]):.0%}')
    q=np.mean(W[:,0]-W[:,2]<r[0]-r[2]); print(f'   learner steadiness minus holding steadiness: beats {q:.0%}')
