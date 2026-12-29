"""Our own idea, on real ships: daily tankers through 28 sea chokepoints (IMF PortWatch, 2019-2026), used 14 days late. python tankers.py PST outside.json
Learn on 2020-2022, then every New Year on all past years; blind 2023-2026. Luck: the same ships moved in time, 60 copies. Later corrections of the ship counts cannot be seen."""
from rounds_web import *; c=pd.read_csv(WEB+'/choke.csv',parse_dates=['date']); P=json.load(open(sys.argv[2]))
def series():
    o={}
    for m in ('n_tanker','capacity_tanker'):
        t=c.pivot_table(index='date',columns='portname',values=m); t['all together']=t.sum(axis=1); t['Gulf and Red Sea']=t[['Strait of Hormuz','Bab el-Mandeb Strait','Suez Canal']].sum(axis=1)
        for k in t:
            if t[k].mean()<(1 if m=='n_tanker' else 1e4): continue
            l=np.log(t[k].rolling(7).mean().clip(lower=t[k].mean()*.02)); b=np.log(t[k].rolling(28).mean().clip(lower=t[k].mean()*.02))
            for n,x in (('week against 3 months',l-np.log(t[k].rolling(91).mean())),('month against year',b-np.log(t[k].rolling(365,min_periods=300).mean())),('month against last month',b-b.shift(28))): o[f"{k}, {'ships' if m=='n_tanker' else 'tonnes'}, {n}"]=x
    d=pd.DataFrame(o); d.index=d.index+pd.Timedelta(days=14); return d
D=series(); days=pd.bdate_range('2018-01-01','2026-12-28'); sd=D.rolling(365,min_periods=120).std()
def conds(shift=0):
    A,B=D,sd
    if shift: A=pd.DataFrame(np.roll(D.to_numpy(),shift,0),D.index,D.columns); B=pd.DataFrame(np.roll(sd.to_numpy(),shift,0),D.index,D.columns)
    q=(A/B).reindex(days,method='ffill'); o={'no ships':pd.Series(True,days)}
    for k in q:
        for w,x in (('up',q[k]>0),('down',q[k]<0),('far up',q[k]>1),('far down',q[k]<-1)): o[f'{k}: {w}']=x
    return o
F_={f:pd.DataFrame({'r':pd.Series(P[f]['close'],pd.to_datetime(P[f]['date'])).pct_change(),'slope':0.})['2018':].fillna(0) for f in ('USO','BNO')}
def go(C):
    T=None
    for m in F_.values():
        Q=list(prep(m)); Q[2]=Q[2][[0]]; Q[4]=np.array([x.reindex(m.index).fillna(False).to_numpy(bool) for x in C.values()]); Q[6]=m.index.year.to_numpy()-2020; sh=(1,len(TREND),len(C),*(len(FEW[k]) for k in ('STOP','TRAIL','TAKE','STAY','SIZE','PAUSE'))); o=np.zeros((int(np.prod(sh)),7),np.float32); sim(*Q,*(np.array(FEW[k],float if k!='STAY' else int) for k in ('STOP','TRAIL','TAKE','STAY','PAUSE')),sh,o,.0015); T=o/2 if T is None else T+o/2
    one=[];many=[];k=0
    for y in range(3,7): s=steady(T[:,:y].sum(1),(T[:,:y]**2).sum(1),y); k=int(s.argmax()); top=np.argpartition(s,-1000)[-1000:]; one.append(T[k,y]); many.append(np.log(np.exp(T[top,y]).mean()))
    g=T.reshape(len(TREND),len(C),-1,7).mean(axis=(0,2)); a,b=g[:,:3].mean(1),g[:,3:].mean(1); return np.array(one),np.array(many),np.corrcoef(a[1:],b[1:])[0,1],g,sh,k,len(T)*2
if __name__=='__main__':
    C=conds(); one,many,ln,g,sh,k,n=go(C); h=np.mean([[np.log(np.prod(1+m.r[str(y)])) for y in range(2020,2027)] for m in F_.values()],0); print(f'{n:,} runs a world'); d=lambda x:1000*np.exp(np.sum(x))
    print(f"blind 2023-2026: best rule $1,000 -> {d(one):,.0f}, average of best 1000 -> {d(many):,.0f}, the same rules without ships, average -> {d(g[0,3:]):,.0f}, holding -> {d(h[3:]):,.0f}\n by year best 1000 {np.round(np.expm1(many),2)}, holding {np.round(np.expm1(h[3:]),2)}"); i=np.unravel_index(k,sh); print(' last pick:',TREND[i[1]],'|',list(C)[i[2]]); print(f' do good ship signals stay good? link 2020-2022 and 2023-2026: {ln:+.2f}')
    R=[go(conds(int(s)))[:3] for s in np.linspace(200,len(D)-200,60)]; print(f" beats this share of 60 moved copies: best rule {np.mean([r[0].sum()<one.sum() for r in R]):.0%}, best 1000 {np.mean([r[1].sum()<many.sum() for r in R]):.0%}, link {np.mean([r[2]<ln for r in R]):.0%}   runs in total {61*n:,}")
    r=pd.concat([m.r for m in F_.values()],axis=1).mean(axis=1)['2020':]; f20=np.log1p(r)[::-1].rolling(20).sum()[::-1].shift(-2); print('\n next 20 trading days after the signal, 2020-2022 / 2023-2026, link with ship change:')
    q=(D/sd).reindex(r.index,method='ffill'); t=pd.DataFrame({'a':q[:'2022'].corrwith(f20[:'2022']),'b':q['2023':].corrwith(f20['2023':])}); w=[x for x in t.index if x.split(',')[0] in ('Strait of Hormuz','Bab el-Mandeb Strait','Suez Canal','Malacca Strait','all together','Gulf and Red Sea','Bosporus Strait') and 'ships' in x]; print(t.loc[w].round(2).to_string(header=['2020-22','2023-26'])); print(' all signals, same sign in both:',f"{(np.sign(t.a)==np.sign(t.b)).mean():.0%} of {len(t)}")
