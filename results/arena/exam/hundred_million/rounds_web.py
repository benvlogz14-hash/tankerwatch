"""Rounds that add material each time. Same blind learning as ../ten_million: choose on past years, trade the next year blind, add it, repeat (blind 1997-2023).
1 prices and curve, exits cut to what the last study found useful  2 learn from 26 markets, trade oil  3 weekly US oil numbers  4 outside world  5 every pair of materials  6 fresh web material  7 fresh web material paired with everything before.
Fixed before the first run. The 2024-2026 fund years were opened once before in ../ten_million, so they are no longer fully fresh.
python rounds.py PST outside.json OUT ROUNDS [first_world n_worlds]   worlds: returns mixed in blocks of 20 days, one order for all markets; everything else stays."""
from material import *; from web import web,W as WEB; import time,itertools,run; from run import sim,prep,CURVE,TREND,CALM,Y0,Y1,steady,say,hold,mix,load; from world import G
F=10; CU=[0,3,8,13,14,9,7,12]; EX=dict(STOP=[1.,.12,.2],TRAIL=[1.,.25],TAKE=[9.,.2,.4],STAY=[9999,60,120],SIZE=[0,1],PAUSE=[20]); CALMS=[0,1,2]
FULL=dict(STOP=run.STOP,TRAIL=run.TRAIL,TAKE=run.TAKE,STAY=run.STAY,SIZE=[0,1],PAUSE=run.PAUSE); FEW=dict(STOP=[1.,.2],TRAIL=[1.],TAKE=[9.],STAY=[9999,120],SIZE=[0,1],PAUSE=[20])
def smooth(s,sh):
    s=s.reshape(sh)
    for ax in (3,4,5,6):
        if s.shape[ax]<3: continue
        s=np.moveaxis(s,ax,0); z=s.copy(); z[1:]+=s[:-1]; z[:-1]+=s[1:]; w=np.full(len(s),3.,np.float32); w[0]=w[-1]=2; s=np.moveaxis(z/w.reshape(-1,*[1]*8),0,ax)
    return s.reshape(-1)
def grid(m,mats,ex,cu,ca,only=None):
    P=list(prep(m)); days=m.index; P[2]=P[2][cu]; c=P[4][ca]; P[4]=np.concatenate([c&x for x in mats(days)]) if mats else c; sh=(len(cu),len(TREND),len(P[4]),*(len(ex[k]) for k in ('STOP','TRAIL','TAKE','STAY','SIZE','PAUSE')))
    ny=Y1-Y0+1
    if only is not None: P[6]=np.where(days>=only,0,-1); ny=1
    o=np.zeros((int(np.prod(sh)),ny),np.float32); sim(*P,*(np.array(ex[k],float if k!='STAY' else int) for k in ('STOP','TRAIL','TAKE','STAY','PAUSE')),sh,o,.0015); return o,sh,P[6]
def play(M,trade,mats,ex,cu,ca,wide=False):
    """yearly results: mean over the oil markets (traded), and the score base: the same, or oil and all markets half each"""
    T=A=None; nt=np.zeros(Y1-Y0+1);na=nt.copy(); runs=0
    for k,m in M.items():
        o,sh,yr=grid(m,mats,ex,cu,ca); has=np.array([(yr==y).sum()>150 for y in range(Y1-Y0+1)]); o*=has; runs+=len(o)
        if k in trade: nt+=has; T=o.copy() if T is None else np.add(T,o,out=T)
        if wide: na+=has; A=o if A is None else np.add(A,o,out=A)
    T/=np.maximum(nt,1).astype(np.float32); return T,(T if not wide else (T+A/np.maximum(na,1).astype(np.float32))/2),sh,runs
def learn(T,B,sh):
    c1=B[:,:F].sum(1);c2=(B[:,:F]**2).sum(1);one=[];many=[]
    for y in range(F,T.shape[1]):
        s=smooth(steady(c1,c2,y),sh); k=int(s.argmax()); top=np.argpartition(s,-1000)[-1000:]; one.append(T[k,y]); many.append(np.log(np.mean(np.exp(T[top,y])))); c1+=B[:,y];c2+=B[:,y]**2
    return np.array(one),np.array(many),smooth(steady(c1,c2,T.shape[1]),sh)
if __name__=='__main__':
    pst,outp,out,which=sys.argv[1:5]; W=range(int(sys.argv[5]),int(sys.argv[5])+int(sys.argv[6])) if len(sys.argv)>5 else [None]; oil=run.markets(pst); allm=dict(oil)
    if '2' in which or '4' in which:
        for s in ' '.join(v for g,v in G.items()).split():
            if s in ('CRUDE_W','GASOIL','HEATOIL','GASOILINE','BRENT-LAST','ALUMINIUM_LME'): continue
            d=load(pst,s); allm[s]=d[(d.index>='1985')&(d.index<f'{Y1+1}')]
    dd=pd.DatetimeIndex(sorted(set().union(*[m.index for m in allm.values()],pd.bdate_range('2019-01-01','2026-12-28')))); w3=weekly(dd); w4=outside(outp,dd) if outp!='-' else {}; w3={'no filter':pd.Series(True,dd),**w3}; w4={'no filter':pd.Series(True,dd),**w4}; pairs={f'{a} + {b}':w5[a]&w5[b] for w5 in [{**w3,**w4}] for a,b in itertools.combinations(w5,2)}
    w6={'no filter':pd.Series(True,dd),**web(dd)} if WEB else {}; mixd={f'{a} + {b}':w6[a]&{**w3,**w4}[b] for a in w6 if a!='no filter' for b in {**w3,**w4} if b!='no filter'}; put=lambda D:lambda days:[c.reindex(days).fillna(False).to_numpy(bool) for c in D.values()]
    R={'1':('prices and curve',oil,None,None,EX,CU,CALMS,False),'2':('learn from all markets',allm,None,None,FULL,list(range(16)),[0,1,2,3],True),'3':('+ weekly oil numbers',oil,w3,put(w3),EX,CU,CALMS,False),
       '4':('+ outside world, all markets',allm,w4,put(w4),EX,CU,CALMS,True),'5':('+ every pair of materials',oil,pairs,put(pairs),FEW,CU,[0,2],False),'6':('+ fresh web material',oil,w6,put(w6),EX,CU,CALMS,False),'7':('+ fresh web material paired with all before',oil,mixd,put(mixd),FEW,CU,[0,2],False)}; res={}; total=0
    for w in W:
        for q in which:
            n,M,D,mats,ex,cu,ca,wide=R[q]; t=time.time(); M=mix(M,w) if w is not None else M; T,B,sh,runs=play(M,oil,mats,ex,cu,ca,wide); one,many,s=learn(T,B,sh); h=hold({k:M[k] for k in oil})[F:]; total+=runs
            if w is not None: print('world',w,'round',q,f'{runs:,}',*np.round([one.mean()/one.std(),many.mean()/many.std(),(one-h).mean(),(many-h).mean()],3),flush=True); continue
            if q==which[0]: say('just holding',h,h)
            print(f"\nROUND {q} {n}: {runs:,} runs, {time.time()-t:.0f} s"); say(' best rule each year',one,h); say(' average of best 1000',many,h); res[q]=[one.mean()/one.std(),many.mean()/many.std(),(one-h).mean(),(many-h).mean()]
            nm=lambda k:(lambda i:(CURVE[cu[i[0]]][0],TREND[i[1]],list(D)[i[2]//len(ca)] if D else '',CALM[ca[i[2]%len(ca)]][0],'stop',ex['STOP'][i[3]],'take',ex['TAKE'][i[5]],'stay',ex['STAY'][i[6]]))(np.unravel_index(k,sh)); print('  pick for 2024:',*nm(int(s.argmax())))
            if D:
                g=T.reshape(sh[0],sh[1],len(D),-1,T.shape[1]).mean(axis=(0,1,3),dtype=np.float64); a,b=g[:,:19].mean(1),g[:,19:].mean(1); o=np.argsort(-a)[:5]; print('  materials: link between 1987-2005 and 2006-2023',f'{np.corrcoef(a,b)[0,1]:+.2f}; best early:',[(list(D)[i],f'{np.expm1(a[i]):+.1%} then {np.expm1(b[i]):+.1%}') for i in o])
            if q!='2' and outp!='-':
                e=int(np.prod(sh[1:])); s0=s[:e]; k=int(s0.argmax()); top=np.argpartition(s0,-1000)[-1000:]; P=json.load(open(outp)); line=[]
                for f in ('USO','BNO','UGA','DBO'):
                    p=pd.Series(P[f]['close'],pd.to_datetime(P[f]['date'])); m=pd.DataFrame({'r':p.pct_change().fillna(0),'slope':0.}); m=m[m.index>='2019']; o=grid(m,mats,ex,[0],ca,'2024-01-01')[0][:,0]; line.append(f"{f} {1000*np.exp(o[k]):,.0f} / {1000*np.exp(o[top]).mean():,.0f} (hold {1000*np.prod(1+m.r['2024':]):,.0f})")
                print('  2024-2026 without curve rules, best / best 1000:',' | '.join(line),'\n   pick:',*nm(k),flush=True)
            del T,B
    print(f'\nruns in total: {total:,}')
    if W==[None]: json.dump(res,open(out+'/rounds.json','w'),default=float)
