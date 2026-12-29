import sys,json; sys.path.insert(0,'/home/user/tankerwatch')
import pandas as pd,numpy as np,glob
from tankerwatch.research.arena import *
S='/tmp/claude-0/s/474386326014/scratchpad/'
a,b=int(sys.argv[1]),int(sys.argv[2]); d=pd.read_csv(S+'vault/all.csv',index_col=0).iloc[:b]; out={}
print(f"{'rule':30}profit20+  $10->  hold  steady hold  fall inoil luck peek | $50 a test: total won/lost, holding")
for f in sys.argv[3:]:
    r=load_rule(f); e=exam(r,d,start=a); p=d.price.to_numpy(); ret=np.append(0,p[1:]/p[:-1]-1); size=e['days_each']; k=len(d)-size*100
    fifty=lambda w:float(50*(np.prod(1+daily(w,ret)[k:].reshape(100,size),1)-1).sum())
    e['fifty_total'],e['fifty_holding']=fifty(wishes(r,d)),fifty(np.ones(len(d))); n=f.split('/')[-1][:-3]; out[n]=e
    print(f"{n:30}{e['in_profit']:4}{e['tests_20pct']:4}{e['ten_dollars']:8.2f}{e['ten_dollars_holding']:6.2f}{e['steadiness']:7.2f}{e['steadiness_holding']:5.2f}{e['worst_fall']:6.0%}{e['time_in_oil']:6.0%}{e['beats_luck']:5.0%} {e['peeks']} | {e['fifty_total']:7.1f}{e['fifty_holding']:7.1f}")
print('holding in profit',e['in_profit_holding'],'days each',e['days_each']); json.dump(out,open(S+f'vault/grade_{a}.json','w'))
