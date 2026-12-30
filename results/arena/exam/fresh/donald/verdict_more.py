"""Jeffrey's three questions about verdict.py: with and without a crash inside the stretch, uncertainty from whole years, and how long until a verdict.
Crash = the stretch touches 2008-07 to 2009-06, 2014-10 to 2016-06 or 2020-01 to 2020-12.
python verdict_more.py PYSYSTEMTRADE_DIR"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(HERE + '/verdict.py').read().replace('HERE = os.path.dirname(os.path.abspath(__file__))', '')
exec(src[:src.index('\nmain()\n')])          # the same prices, positions and lead() as verdict.py

LONG = (63, 126, 252, 504, 756, 1260, 1764, 2520)
CRASH = [('2008-07', '2009-06'), ('2014-10', '2016-06'), ('2020-01', '2020-12')]
rows = []
for k, (p, _, _) in D.items():
    r = p.pct_change().fillna(0)['1997':'2023']
    days = r.index
    call = G['KEEP'][k].reindex(days).fillna(1.).to_numpy()
    r = r.to_numpy()
    n = len(r)
    bad = np.zeros(n)
    for a, b in CRASH:
        bad[(days >= a) & (days < pd.Timestamp(b) + pd.offsets.MonthBegin(1))] = 1
    bad = np.concatenate([[0], bad.cumsum()])
    copies = np.stack([np.roll(call, int(s)) for s in rng.integers(250, n - 250, 100)], 1)
    a, b = (np.concatenate([np.zeros((1, x.shape[1])), x.cumsum(0)]) for x in (lead(call[:, None], r), lead(copies, r)))
    for d in LONG:
        s = np.arange(0, n - d, 5)
        mine, theirs = (a[s + d] - a[s])[:, 0], b[s + d] - b[s]
        rows.append(pd.DataFrame({'d': d, 'year': days[s].year, 'crash': bad[s + d] > bad[s], 'ahead': mine > 1e-12, 'level': np.abs(mine) <= 1e-12,
                                  'w_ahead': (theirs > 1e-12).mean(1), 'w_level': (np.abs(theirs) <= 1e-12).mean(1),
                                  'pass': (mine > 1e-12) & ((theirs < mine[:, None] - 1e-12).mean(1) >= .95)}))
R = pd.concat(rows)


def line(x):
    behind = 1 - x.ahead.mean() - x.level.mean()
    return (f"{x.ahead.mean():6.0%} {x.level.mean():6.0%} {behind:6.0%}   | {x.w_ahead.mean():6.0%} {x.w_level.mean():6.0%} "
            f"{1 - x.w_ahead.mean() - x.w_level.mean():6.0%}   | {x['pass'].mean():6.0%}")


for title, part in (('all stretches', R), ('a crash inside', R[R.crash]), ('no crash inside', R[~R.crash])):
    print(f"\n{title}\n  days    week-ahead call          worthless copies        call passes\n          ahead  level behind   |  ahead  level behind   |")
    for d in LONG:
        x = part[part.d == d]
        if len(x) >= 100:
            print(f'  {d:5} {line(x)}   ({x.year.nunique()} start years)')

print('\nlead of the call over a worthless copy, points more often ahead of holding; 95 % range from drawing whole start years')
for d in LONG[:6]:
    y = R[R.d == d].groupby('year')[['ahead', 'w_ahead']].mean()
    gap = (y.ahead - y.w_ahead).to_numpy()
    draw = [rng.choice(gap, len(gap)).mean() for _ in range(5000)]
    print(f'  {d:5} days: {100 * gap.mean():+5.1f} ({100 * np.quantile(draw, .025):+.1f} to {100 * np.quantile(draw, .975):+.1f})')
ok = [d for d in LONG if R[R.d == d].ahead.mean() >= .8]
print('\nfirst length at which the call is ahead of holding in 80 % of stretches:', f'{ok[0]} trading days, about {ok[0] / 252:.0f} years' if ok else 'not within 10 years')
