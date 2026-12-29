"""How to win 80 % of trades and still not have a good rule: sell at a small profit, sit out a big loss. python trick.py long.json"""
import sys,json,numpy as np
D=json.load(open(sys.argv[1]))
for s in ('USO','BNO'):
    c=np.array(D[s]['close'])
    for up,dn in ((.01,.10),(.02,.20),(.05,.05)):
        m=1.;w=n=0;e=c[0];worst=0
        for x in c[1:]:
            r=x/e-1
            if r>=up or r<=-dn: m*=(1+r)*(1-.0015)**2; n+=1; w+=r>.003; worst=min(worst,r); e=x
        print(f"{s} from {D[s]['date'][0]}: sell at +{up:.0%} or -{dn:.0%}: {n} trades, {w/n:.0%} won, $1,000 became ${1000*m:,.0f}; just holding ${1000*c[-1]/c[0]:,.0f}")
