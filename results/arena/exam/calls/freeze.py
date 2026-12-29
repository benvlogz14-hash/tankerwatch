"""The version for the app: only price facts of the market itself. Blind result of exactly this version, then the rules learned from ALL years are frozen into the app.
python freeze.py PST outside.json"""
import calls as c,sys,re,json,numpy as np,pandas as pd
D,_,part,first=c.daily(sys.argv[1],sys.argv[2]); own=re.compile(r'\d+-step move|gap to|place in|wildness now'); D={k:(p,[o[i] for i in range(len(n)) if own.match(n[i])],[m for m in n if own.match(m)]) for k,(p,o,n) in D.items()}
r,_,C=c.world(D,{'week':5},part,first,talk=True); real=dict(c.NOW); print(C,'price facts')
for n in (100,):
    m=[]
    for p,_,_ in D.values(): x=p.pct_change().fillna(0); w=(p>p.rolling(n).mean()).astype(float).shift(2).fillna(0); m.append((np.log1p(w*x)-.0015*w.diff().abs().fillna(0))[str(first):].sum())
    print(f'100-day average, same years: $1,000 -> {1000*np.exp(np.mean(m)):,.0f}')
R=[c.world(D,{'week':5},part,first,shift=(i+1)/61)[0]['week'] for i in range(60)]; print('beats this share of 60 lucky worlds: money',f"{np.mean([q['avoid']<r['week']['avoid'] for q in R]):.0%}, drop calls right {np.mean([q['down']<r['week']['down'] for q in R]):.0%}")
names=[n for n in next(iter(D.values()))[2] if all(n in v[2] for v in D.values())]; N=np.zeros((C,C));A=N.copy();Q=N.copy()
for p,o,n in D.values():
    d=dict(zip(n,o)); b=np.array([d[a] for a in names],float).T; v=p.to_numpy(float); f=np.clip(v[6:]/v[1:-5]-1,-.2,.2)[:,None]; b=b[:len(f)]; N+=b.T@b; A+=b.T@(b*f); Q+=b.T@(b*f*f)
with np.errstate(all='ignore'): m=A/N; t=m/np.sqrt(np.maximum(Q/N-m*m,1e-12)/N)
t[(N<60)|~np.triu(np.ones((C,C),bool))]=0; t=t.ravel(); up=np.argpartition(t,-200)[-200:]; dn=np.argpartition(t,200)[:200]
def one(n): a=re.match(r'(?:(\d+)-step (move)|(gap) to (\d+)-step average|(place) in (\d+)-step range|(wildness) now) (over|under) (.+)$',n); return [a[2] or a[3] or a[5] or a[7],int(a[1] or a[4] or a[6] or 0),a[8],float(a[9])]
line=min(0.,float(np.mean([v[2] for v in real.values()]))); out={'learned_through':'2026-12-28','drop_line':round(line,4),'up':[[one(names[i//C]),one(names[i%C])] for i in up],'down':[[one(names[i//C]),one(names[i%C])] for i in dn]}
json.dump(out,open(c.H+'/../../../../tankerwatch/trading/week_rules.json','w'),separators=(',',':')); print('lines by market',{k[1]:round(v[2],3) for k,v in real.items()}); print('frozen: 200 rise rules, 200 drop rules, drop line',line)
