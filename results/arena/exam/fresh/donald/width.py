"""Do many markets give a verdict sooner than one? Planned on pull request 44 before the first run.
The 100-day average on markets outside oil, 1997-2023: one market at a time, and all of them as one basket in equal parts.
Copies are slid by the same number of days in every market, so the markets still move together.

  money   ahead of holding AND better than 95 of 100 copies
  fall    a smaller worst fall than 95 of 100 copies

"truly good" = other copies with a real gain put on top, a little every day (kinder than real life).
python width.py PYSYSTEMTRADE_DIR          equal money, the verdict
python width.py PYSYSTEMTRADE_DIR risk     basket only, each market weighed by its own past year of swings (moving the weights is not charged)"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE + '/../../endless']
import endless as e
import numpy as np
import pandas as pd

DAYS = (63, 126, 252, 504, 756, 1260)
STEP = 10
rng = np.random.default_rng(20)

sc = e.School(sys.argv[1], '-', 0)
P = {k: p for k, p in sc.X.items() if p.index[0] < pd.Timestamp('1996-06-01') and p.index[-1] > pd.Timestamp('2023-11-30')}
days = pd.bdate_range('1997-01-01', '2023-12-29')
hold = np.stack([p.reindex(days, method='ffill').pct_change().fillna(0).to_numpy() for p in P.values()], 1)
rule = np.stack([(p > p.rolling(100).mean()).astype(float).shift(2).reindex(days, method='ffill').fillna(0).to_numpy() for p in P.values()], 1)
n, M = hold.shape
RISK = 'risk' in sys.argv[2:]
calm = 1 / pd.DataFrame(hold).rolling(250, min_periods=60).std().shift(2).bfill().to_numpy()
W = calm / calm.sum(1, keepdims=True) if RISK else np.full((n, M), 1 / M)      # shares in the basket, known two days before
print(f'{M} markets: {" ".join(P)}')


def gains(pos):
    """Daily gain per market after costs, days x markets."""
    return pos * hold - e.COST * np.abs(np.diff(pos, axis=0, prepend=pos[:1]))


def worst_fall(logs):
    """Worst fall inside each stretch. logs: starts x days x rules, summed logs."""
    return (np.maximum.accumulate(logs, axis=1) - logs).max(axis=1)


slides = rng.integers(250, n - 250, 100)
tests = rng.integers(250, n - 250, 30)
copy_gain = np.stack([gains(np.roll(rule, int(s), 0)) for s in slides], 2)       # days x markets x copies
test_gain = np.stack([gains(np.roll(rule, int(s), 0)) for s in tests], 2)
rule_gain = gains(rule)[:, :, None]


def judge(h, r, c):
    """h: days, r and c: days x rules, simple daily gains. Returns per length the pass shares and the yearly spread."""
    H, R, C = (np.concatenate([np.zeros((1, x.shape[1])), np.log1p(x).cumsum(0)]) for x in (h[:, None], r, c))
    out = {}
    for d in DAYS:
        s = np.arange(0, n - d, STEP)
        mr, mc, mh = (x[s + d] - x[s] for x in (R, C, H))
        money = (mr > mh) & ((mc[:, None, :] < mr[:, :, None] - 1e-12).mean(2) >= .95)
        fr, fc = [], []
        for part in np.array_split(s, max(1, len(s) * d // 60000)):
            i = part[:, None] + np.arange(d + 1)
            fr.append(worst_fall(R[i]))
            fc.append(worst_fall(C[i]))
        fr, fc = np.concatenate(fr), np.concatenate(fc)
        fall = (fc[:, None, :] > fr[:, :, None] + 1e-12).mean(2) >= .95
        out[d] = (money.mean(1), fall.mean(1), days[s].year)
    return out


def years(v, y):
    g = pd.Series(v).groupby(np.asarray(y)).mean().to_numpy()
    draw = [rng.choice(g, len(g)).mean() for _ in range(2000)]
    return np.quantile(draw, .025), np.quantile(draw, .975)


def mean(x, g):
    w = W[:, g] / W[:, g].sum(1, keepdims=True)
    return np.einsum('dm...,dm->d...', x[:, g], w)


GAIN = {'worthless': 0, 'truly good, +3 % a year': .03, 'truly good, +5 % a year': .05, 'truly good, +10 % a year': .10}
RES = {}
WIDTHS = ('basket',) if RISK else ('one market', 'basket')
for width in WIDTHS:
    groups = [[j] for j in range(M)] if width == 'one market' else [list(range(M))]
    for name in ['100-day average', *GAIN]:
        src = rule_gain if name == '100-day average' else test_gain + GAIN[name] / 252
        parts = [judge(*(mean(x, g) for x in (hold, src, copy_gain))) for g in groups]
        for d in DAYS:
            RES[width, name, d] = [np.mean([p[d][i] for p in parts], 0) for i in (0, 1)] + [parts[0][d][2]]
    print(width, 'done', file=sys.stderr, flush=True)

for i, verdict in enumerate(('money', 'fall')):
    print(f'\npasses the {verdict} verdict' + ' ' * 14 + ''.join(f'{d:>8}' for d in DAYS) + '   trading days')
    for width in WIDTHS:
        for name in ['100-day average', *GAIN]:
            print(f'  {width:10} {name:25}' + ''.join(f'{RES[width, name, d][i].mean():8.0%}' for d in DAYS))
        lo_hi = [years(RES[width, '100-day average', d][i], RES[width, '100-day average', d][2]) for d in DAYS]
        print(f'  {"":10} {"  average, 95 % range":25}' + ''.join(f'{f"{a:.0%}-{b:.0%}":>8}' for a, b in lo_hi))
every = list(range(M))
base = lambda x: 1000 * np.exp(np.log1p(x).sum())
print(f'\n$1,000 in the basket 1997-2023: holding ${base(mean(hold, every)):,.0f}, 100-day average ${base(mean(rule_gain, every)[:, 0]):,.0f}, middle copy ${np.median([base(x) for x in mean(copy_gain, every).T]):,.0f}')
