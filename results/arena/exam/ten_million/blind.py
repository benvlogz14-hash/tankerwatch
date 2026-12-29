"""The learner's pick after 2023, on fund prices it never saw: 2024 to December 2026. python blind.py PYSYSTEMTRADE_DIR long.json
The curve of 2024-2026 is not free to get, so only rules without the curve can take part."""
import json; from run import *
M=markets(sys.argv[1]); X,_=everything(M); s=smooth(steady(X.sum(1),(X**2).sum(1),X.shape[1])); none=N//len(CURVE); s=s[:none]; k=int(s.argmax()); top=np.argpartition(s,-1000)[-1000:]; print('pick:',name(k))
D=json.load(open(sys.argv[2])); import run
def test(f,a,b):
    p=pd.Series(D[f]['close'],pd.to_datetime(D[f]['date'])); m=pd.DataFrame({'r':p.pct_change().fillna(0),'slope':0.}); m=m[(m.index>='2019')&(m.index<b)]; P=list(prep(m)); P[6]=np.where(m.index>=a,0,-1); o=np.zeros((none,1),np.float32); P[2]=P[2][:1]
    sim(*P,np.array(STOP),np.array(TRAIL),np.array(TAKE),np.array(STAY),np.array(PAUSE),(1,)+SH[1:],o,.0015); h=np.prod(1+m.r[a:]); print(f"  {f:4} {a} to {str(m.index[-1])[:10]}: best rule $1,000 -> {1000*np.exp(o[k,0]):,.0f}, average of best 1000 -> {1000*np.exp(o[top,0]).mean():,.0f}, holding -> {1000*h:,.0f}; better than {np.mean(o[:,0]<o[k,0]):.0%} of all {none:,} rules")
for f in ('USO','BNO','UGA','DBO'): test(f,'2024-01-01','2027-01-01')
