"""Run from the repository root. False "waiting" events on harmless traffic: ships arrive at random and lie still for a while. The average never changes. Needs pull request 47 (PULSE version 2)."""
import sys; sys.path.insert(0,'.')
import numpy as np
from collections import deque
from tankerwatch.trading import pulse
rng=np.random.default_rng(7); DAYS=30*40
def run(u,stay,group,day):
    H=DAYS*24; rate=u/stay/group; t=np.arange(H)
    r=rate*(1+0.8*np.sin(2*np.pi*t/24)) if day else np.full(H,rate)
    diff=np.zeros(H+1)
    for h,n in enumerate(rng.poisson(r)):
        for _ in range(n):
            for s in rng.exponential(stay,group): diff[h]+=1; diff[min(H,h+int(s)+1)]-=1
    n=np.cumsum(diff)[:H].astype(int)[240:]
    ev=0; block=-1; W=pulse.USUAL_DAYS*24
    med=np.array([np.median(n[max(0,i-W):i]) if i>=pulse.NEED_READINGS else 0 for i in range(len(n))])
    for i in range(pulse.NEED_READINGS,len(n)):
        if i>block and n[i]>2*med[i] and pulse.events({'heard':99,'still':int(n[i]),'passed':0},[{'heard':99,'still':med[i],'passed':0}]*pulse.NEED_READINGS):
            ev+=1; block=i+pulse.HOLD_H
    return ev/(len(n)/720)
print('usual  stay h  alone  daily rhythm  groups of 3   (false events a month)')
for u in (8,12,20,40):
    for stay in (12,48,120): print(f'{u:5} {stay:7} {run(u,stay,1,0):6.2f} {run(u,stay,1,1):12.2f} {run(u,stay,3,0):12.2f}')
