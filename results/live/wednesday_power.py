"""How good are the marks of the Wednesday number (tankerwatch/analytics/wednesday.py)? Played on the real import numbers of 2015-2026 with made-up ships.
'Right to 0.5' = the ship count swings as much as the real number does around its 4-week average, and moves with it to that degree (1 = perfectly, 0 = pure chance).
Belongs to version 2 (imports, 26 guesses), which version 3 replaced on 31 December 2026. It no longer runs with today's wednesday.py; the marks of version 3 are in results/ships/LOCK3.md."""
import asyncio,sys; sys.path.insert(0,'.')
import numpy as np
from datetime import timedelta
from tankerwatch.analytics import wednesday as w
n=asyncio.run(w.fetch()); wk=[d for d in sorted(n) if d.year>=2015 and all(d-timedelta(days=7*i) in n for i in (1,2,3,4,52))]
R=[dict(week=d.isoformat(),actual=n[d],last_week=n[d-timedelta(days=7)],last_year=n[d-timedelta(days=364)],average=np.mean([n[d-timedelta(days=7*i)] for i in (1,2,3,4)])) for d in wk]
off=np.array([r['actual']-r['average'] for r in R]); sd=off.std(); rng=np.random.default_rng(1); H=w.NEED_GUESSES; w.COPIES=200
print(f'{len(R)} weeks, {wk[0]} to {wk[-1]}. Average miss: last week {np.mean([abs(r["last_week"]-r["actual"]) for r in R]):.0f}, last year {np.mean([abs(r["last_year"]-r["actual"]) for r in R]):.0f}, average of 4 weeks {np.mean(abs(off)):.0f}')
st=range(len(R)-H); m=lambda i,k:np.mean([abs(r[k]-r['actual']) for r in R[i:i+H]])
print(f'The plain average, with no ships at all, beats last week AND last year in {np.mean([m(i,"average")<min(m(i,"last_week"),m(i,"last_year")) for i in st]):.0%} of all half-years')
for right in (0,.3,.5,.7,.9):
    two=three=ok=0; N=1500
    for _ in range(N):
        i=int(rng.integers(len(R)-H)); ship=right*off[i:i+H]+np.sqrt(1-right**2)*sd*rng.normal(size=H)
        v=w.verdict([dict(r,guess=r['average']+w.SHARE*s) for r,s in zip(R[i:i+H],ship)]); x=v['miss']; two+=x['guess']<min(x['last_week'],x['last_year']); three+=x['guess']<min(x['last_week'],x['last_year'],x['average']); ok+=v['passed']
    print(f'ships right to {right}: beat the two old rivals {two/N:.0%} | all three {three/N:.0%} | all three and the copies (our mark) {ok/N:.0%}',flush=True)
