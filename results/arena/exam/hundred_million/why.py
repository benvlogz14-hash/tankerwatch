"""Why does it go well or badly? What oil funds made a year, on days after each condition was on, in three separate stretches. python why.py PST outside.json"""
from material import *; import run
M=run.markets(sys.argv[1]); D=json.load(open(sys.argv[2])); x=pd.concat([m.r for k,m in M.items() if k in ('US oil','gas oil','heating oil')],axis=1).mean(axis=1); f=pd.concat([pd.Series(D[s]['close'],pd.to_datetime(D[s]['date'])).pct_change() for s in ('USO','BNO')],axis=1).mean(axis=1); r=pd.concat([x[:'2023'],f['2024':]]); r=r[r.index>='1987']; days=r.index
C={**weekly(days),**outside(sys.argv[2],days)}; lr=np.log(1+r); px=lr.cumsum()
for n in (63,252): C[f'oil itself {n} days up']=px.diff(n)>0; C[f'oil itself {n} days down']=px.diff(n)<0
v=r.rolling(20).std(); u=r.expanding(250).std(); C['wild prices']=v>u; C['calm prices']=v<u
g=M['US oil'].slope.rolling(20).mean().reindex(days); C['curve pays you']=g<0; C['curve costs you']=g>0
E=[('1987','2005'),('2006','2023'),('2024','2026')]; rows=[]
for n,c in C.items():
    c=c.fillna(False).astype(bool).shift(2,fill_value=False); z=[]
    for a,b in E: k=c[a:b]; q=r[a:b][k]; z+=[252*q.mean() if len(q)>60 else np.nan]
    rows.append([n,*z,c.mean()])
t=pd.DataFrame(rows,columns=['when','1987-2005','2006-2023','2024-2026','share of days']).set_index('when'); base=[252*r[a:b].mean() for a,b in E]; print('average a year, always in:',[f'{b:+.0%}' for b in base]); t['same way every time']=[('better' if all(d>0 for d in z) else 'worse' if all(d<0 for d in z) else '') if len(z:=[q-b for q,b in zip(w[:3],base) if q==q])>=2 else '' for w in t.values.tolist()]
pd.set_option('display.width',200); pd.set_option('display.max_rows',200); print(t.sort_values('2006-2023',ascending=False).to_string(float_format=lambda q:f'{q:+.0%}')); print('\nsame way in every stretch:',(t.iloc[:,-1]!='').sum(),'of',len(t),'(by luck about',round(sum(.25 if t.iloc[i,:3].notna().all() else .5 for i in range(len(t)))),')')
