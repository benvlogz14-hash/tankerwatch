"""The same test for dead simple rules: hold, but step out when the price is under its average. And how the learner did year by year."""
import calls as c,sys,numpy as np,pandas as pd
D,_,part,first=c.daily(sys.argv[1],sys.argv[2])
for n in (50,100,150,200,250):
    e=[];f=[]
    for k,(p,_,_) in D.items(): r=p.pct_change().fillna(0); w=(p>p.rolling(n).mean()).astype(float).shift(2).fillna(0); g=(np.log1p(w*r)-.0015*w.diff().abs().fillna(0))[str(first):]; e.append(g.sum()); u=g.cumsum(); f.append(1-np.exp((u-u.cummax()).min()))
    print(f'step out under the {n}-day average: $1,000 -> {1000*np.exp(np.mean(e)):,.0f}, worst fall {np.mean(f):.0%}')
c.world(D,{'week':5},part,first,talk=True)
for (h,k),(d,s,lo,hi) in c.NOW.items(): print(f"{k}: last day {d.date()}, score {s:+.3f}; a drop call needs under {min(lo,0):+.3f}, a rise call over {max(hi,0):+.3f} -> {'DROP: step out' if s<min(lo,0) else 'RISE' if s>max(hi,0) else 'no call: hold'}")
