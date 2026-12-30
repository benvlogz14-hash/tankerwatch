"""Rank the 20 markets outside oil against each other, own the best 5. Everything was fixed on pull request 44 before the first run.

Chosen on the last trading day of each month, in place two trading days later, 0.15 % cost per change, equal parts that drift until the next change.
  strength   the gain over the past 252 days without the last 21
  slope      near price above far price, per year, average of the last 21 days
  both       the mean of the two ranks
Copies: the whole table of scores slid by one number of days for all markets.
Mark, in 1997-2010 AND in 2011-2023: more money than all 20 in equal parts (set equal each month, same costs), and better than 95 of 100 copies.
A study only: the founders allow USO and BNO, nothing else.
python ranking.py PYSYSTEMTRADE_DIR [jeffrey]"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE + '/../../curve_world', HERE + '/../../endless']
import numpy as np
import pandas as pd
from world import load

MARKETS = 'GAS_US GOLD SILVER COPPER PLAT PALLAD CORN WHEAT REDWHEAT SOYBEAN SOYMEAL SOYOIL RICE COCOA SUGAR11 COTTON2 OJ LIVECOW FEEDCOW LEANHOG'.split()
if 'jeffrey' in sys.argv[2:]:             # the list of ranking_recount.py
    MARKETS = [{'PALLAD': 'OAT', 'OJ': 'COFFEE'}.get(k, k) for k in MARKETS]
COST, BEST = .0015, 5
HALVES = (('1997', '2010'), ('2011', '2023'))
rng = np.random.default_rng(14)

raw = {k: load(sys.argv[1], k) for k in MARKETS}
days = pd.bdate_range('1994-01-03', '2023-12-29')
# market by market: filling the whole table at once leaves holes where only one market had a holiday, and a hole loses two days of gains
price = pd.DataFrame({k: (1 + d.r).cumprod().reindex(days, method='ffill') for k, d in raw.items()})
R = price.pct_change().fillna(0)
for k, d in raw.items():
    assert abs(np.log1p(R[k])['1997':].sum() - np.log1p(d.r.iloc[1:])['1997':'2023'].sum()) < 1e-6, k      # not a day lost
strength = np.log(price.shift(21) / price.shift(252))
slope = -pd.DataFrame({k: d.slope.reindex(days, method='ffill', limit=10) for k, d in raw.items()}).rolling(21, min_periods=10).mean()
SCORES = {'strength': strength, 'slope': slope, 'both': (strength.rank(axis=1) + slope.rank(axis=1)) / 2}
month_end = np.flatnonzero(days.month[:-1] != days.month[1:])
r = R.to_numpy()


def run(score):
    """Daily log gain of the pot. score None = all markets."""
    w = np.zeros(len(MARKETS))
    out = np.zeros(len(days))
    change = {i + 2: i for i in month_end if i + 2 < len(days)}
    for t in range(len(days)):
        if t in change:                                   # weights in place before this day's move
            if score is None:
                new = np.full(len(MARKETS), 1 / len(MARKETS))
            else:
                x = np.where(np.isnan(score[change[t]]), -np.inf, score[change[t]])
                new = np.zeros(len(MARKETS))
                if np.isfinite(x).sum() >= BEST:
                    new[np.argsort(-x, kind='stable')[:BEST]] = 1 / BEST
            out[t] -= COST * np.abs(new - w).sum()
            w = new
        g = w * (1 + r[t])
        total = g.sum() + 1 - w.sum()
        out[t] += np.log(total)
        w = g / total
    return pd.Series(out, days)


money = lambda x, a, b: 1000 * np.exp(x[a:b].sum())
fall = lambda x: 1 - np.exp((x.cumsum() - x.cumsum().cummax()).min())
hold = run(None)
print(f'{len(MARKETS)} markets\n{"":12}' + ''.join(f'{a}-{b:<34}' for a, b in HALVES) + 'worst fall')
print(f'{"all 20":12}' + ''.join(f'${money(hold, a, b):<6,.0f}{"":32}' for a, b in HALVES) + f'{fall(hold["1997":]):.0%}')
for name, s in SCORES.items():
    s = s.to_numpy()
    me = run(s)
    start = int(np.searchsorted(days, pd.Timestamp('1995-01-02')))        # the scores exist from here
    copies = []
    for k in np.linspace(.04, .96, 100):
        c = s.copy()
        c[start:] = np.roll(s[start:], int(k * (len(s) - start)), 0)
        copies.append(run(c))
    line, ok = '', []
    for a, b in HALVES:
        lucky = np.array([money(c, a, b) for c in copies])
        m = money(me, a, b)
        better = np.mean(lucky < m)
        ok += [m > money(hold, a, b) and better >= .95]
        line += f'${m:<6,.0f}beats {better:4.0%} (middle ${np.median(lucky):,.0f})'.ljust(39)
    print(f'{name:12}{line}{fall(me["1997":]):.0%}   {"PASSED" if all(ok) else "not passed"}', flush=True)
