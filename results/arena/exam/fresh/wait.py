"""The diary says: short exits lose, long ones win. So wait until a drop call has lasted N days before stepping out? All tried values are shown, none picked. python wait.py PST outside.json FRESH"""
import sys,os,re; H=os.path.dirname(os.path.abspath(__file__)); sys.path[:0]=[H,H+'/../calls']; import calls as c,numpy as np,pandas as pd
from facts import facts
D,_,part,first=c.daily(sys.argv[1],sys.argv[2]); own=re.compile(r'\d+-step move|gap to|place in|wildness now'); D={k:(p,[o[i] for i in range(len(n)) if own.match(n[i])],[m for m in n if own.match(m)]) for k,(p,o,n) in D.items()}
s=open(c.__file__).read().split("if __name__=='__main__'")[0]; assert s.count("avoid.append(g_.sum());")==1; s=s.replace("avoid.append(g_.sum());","avoid.append(g_.sum()); KEEP[k]=pd.DataFrame({'pos':po,'me':np.log1p(po*r)-COST*do,'hold':np.log1p(np.nan_to_num(r))},p.index)[i:];"); g={'__file__':c.__file__,'__name__':'x','KEEP':{}}; exec(s,g); g['world'](D,{'week':5},part,first); K=g['KEEP']; me=pd.concat([v.me for v in K.values()],axis=1,keys=K).fillna(0); ho=pd.concat([v.hold for v in K.values()],axis=1,keys=K).fillna(0)
m=lambda x:1000*np.exp(x.sum().mean()); H1=slice('1997','2011'); H2=slice('2012','2026'); st=lambda x:x.mean(axis=1).mean()/x.mean(axis=1).std()*252**.5; fall=lambda x:np.mean([1-np.exp((x[k].cumsum()-x[k].cumsum().cummax()).min()) for k in x])
crash=~(((me.index>='2008-07')&(me.index<'2009-07'))|((me.index>='2014-10')&(me.index<'2016-07'))|((me.index>='2020')&(me.index<'2021')))
print('wait  1997-2026   1997-2011   2012-2026   quiet years only   steady  worst fall'); print(f"hold {m(ho):10,.0f} {m(ho[H1]):11,.0f} {m(ho[H2]):11,.0f} {m(ho[crash]):14,.0f} {st(ho):12.2f} {fall(ho):8.0%}")
for n in (0,2,3,5,8,10,15,20,30):
    X={}
    for k,v in K.items():
        out=(v.pos<.999); run=out.groupby((~out).cumsum()).cumsum(); w=v.pos.where(run>n,1.); r=np.expm1(v.hold); X[k]=np.log1p(w*r)-.0015*w.diff().abs().fillna(0)
    x=pd.concat(X,axis=1).fillna(0); print(f"{n:4} {m(x):10,.0f} {m(x[H1]):11,.0f} {m(x[H2]):11,.0f} {m(x[crash]):14,.0f} {st(x):12.2f} {fall(x):8.0%}")
