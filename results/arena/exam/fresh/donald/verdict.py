"""What can the live record prove, and when? The verdict of the Race (docs/RACE.md: more money than holding AND better than 95 of 100 lucky copies)
taken after 63, 126, 252, 504, 756 and 1260 trading days, from every fifth day of the blind years 1997-2023, on each of the four oil markets.

  week-ahead call   the rule in the app, blind (calls/calls.py)
  100-day average   the plain textbook rule
  worthless         lucky copies: the days in and out of the week-ahead call, slid to other dates
  truly good        the same copies with a real gain of 5, 10 or 20 % a year put on top. We KNOW these are good, so a missed pass is a wrong verdict.
                    The gain comes evenly, a little every day. Real gains come in lumps, so a real good rule would pass less often than this

The stretches overlap and share the same few crashes, so the numbers are rougher than they look.
python verdict.py PYSYSTEMTRADE_DIR"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE + '/../../calls')
import calls as c
import numpy as np
import pandas as pd

DAYS = (63, 126, 252, 504, 756, 1260)
COST = c.COST
rng = np.random.default_rng(63)

# The blind positions of the week-ahead call, exactly as fresh/exact.py takes them out of calls.py
D, _, part, first = c.daily(sys.argv[1], '-')
own = re.compile(r'\d+-step move|gap to|place in|wildness now')
D = {k: (p, [o[i] for i in range(len(n)) if own.match(n[i])], [m for m in n if own.match(m)]) for k, (p, o, n) in D.items()}
src = open(c.__file__).read().split("if __name__=='__main__'")[0]
assert src.count("avoid.append(g_.sum());") == 1
src = src.replace("avoid.append(g_.sum());", "avoid.append(g_.sum()); KEEP[k]=pd.Series(po,p.index);")
G = {'__file__': c.__file__, '__name__': 'x', 'KEEP': {}}
exec(src, G)
G['world'](D, {'week': 5}, part, first)


def lead(pos, r):
    """Daily log gain on holding, after costs. pos: days x rules."""
    turn = np.abs(np.diff(pos, axis=0, prepend=pos[:1]))
    return np.log1p(pos * r[:, None]) - COST * turn - np.log1p(r)[:, None]


def main():
    tally = {}
    money = {'week-ahead call': [], '100-day average': [], 'holding': []}
    for k, (p, _, _) in D.items():
        r = p.pct_change().fillna(0)['1997':'2023']
        call = G['KEEP'][k].reindex(r.index).fillna(1.).to_numpy()
        avg = (p > p.rolling(100).mean()).astype(float).shift(2).reindex(r.index).fillna(0).to_numpy()
        r = r.to_numpy()
        n = len(r)
        copies = np.stack([np.roll(call, int(s)) for s in rng.integers(250, n - 250, 100)], 1)
        copies_avg = np.stack([np.roll(avg, int(s)) for s in rng.integers(250, n - 250, 100)], 1)
        judges = {'week-ahead call': (lead(call[:, None], r), lead(copies, r)), '100-day average': (lead(avg[:, None], r), lead(copies_avg, r))}
        money['holding'].append(np.log1p(r).sum())
        for name in ('week-ahead call', '100-day average'):
            money[name].append(np.log1p(r).sum() + judges[name][0].sum())
        test = np.stack([np.roll(call, int(s)) for s in rng.integers(250, n - 250, 40)], 1)      # other copies than the judges
        for name, gain in (('worthless', 0), ('truly good, +5 % a year', .05), ('truly good, +10 % a year', .10), ('truly good, +20 % a year', .20)):
            judges[name] = (lead(test, r) + np.log1p(gain) / 252, judges['week-ahead call'][1])
        for name, (rule, luck) in judges.items():
            a, b = (np.concatenate([np.zeros((1, x.shape[1])), x.cumsum(0)]) for x in (rule, luck))
            for d in DAYS:
                s = np.arange(0, n - d, 5)
                mine, theirs = a[s + d] - a[s], b[s + d] - b[s]
                beat = (theirs[:, None, :] < mine[:, :, None] - 1e-12).mean(2)
                ahead = mine > 1e-12
                tally.setdefault((name, d), []).append((ahead.mean(), (np.abs(mine) < 1e-12).mean(), (ahead & (beat >= .95)).mean()))
    print('check, $1,000 over 1997-2023 (quiet.txt has 9,357, 6,391 and 2,792):', {k: round(1000 * np.exp(np.mean(v))) for k, v in money.items()})
    names = list(dict.fromkeys(n for n, _ in tally))
    for title, i in (('ahead of holding', 0), ('exactly the same as holding', 1), ('PASSES the verdict of the Race', 2)):
        print('\n' + title)
        print(' ' * 27 + ''.join(f'{d:>7}' for d in DAYS) + '   trading days')
        for n in names:
            print(f'  {n:25}' + ''.join(f'{np.mean([x[i] for x in tally[n, d]]):7.1%}' for d in DAYS))


main()
