"""Donald's two findings, rerun:  python results/arena/vetting/check.py   (from the repository root)"""
import io
import subprocess
import sys

sys.path.insert(0, ".")
import numpy as np
import pandas as pd
import pandas.tseries.holiday as H

from tankerwatch.research.arena import exam, wishes

print("1. PEEKING. A rule that steps out only before a big fall it has already seen. Is it caught?")


def cheat(k):
    return lambda d: 1 - (d.price.shift(-2) / d.price.shift(-1) - 1 < -k).astype(float)


def big_day_cuts(rule, d, n=60):
    p = d.price.to_numpy(float); w = wishes(rule, d); size = np.abs(np.append(p[2:] / p[1:-1] - 1, [0, 0])); cuts = np.argsort(-size)[:n] + 1
    return any(not np.allclose(wishes(rule, d.iloc[:c]), w[:c], atol=1e-6) for c in cuts if c > 300)


for m in "ABCD":
    d = pd.read_csv(f"results/arena/school/{m}.csv", index_col=0)
    for k in (.05, .08):
        e = exam(cheat(k), d, start=1000, luck=20)
        print(f"   market {m}, falls over {k:.0%}: arena.py {'caught' if e['peeks'] else 'MISSED'}, cuts at the 60 biggest moves "
              f"{'caught' if big_day_cuts(cheat(k), d) else 'MISSED'}; steadiness {e['steadiness']:.2f}, holding {e['steadiness_holding']:.2f}")

print("2. SWITCH DATES in tools/fund_like.py against a real business calendar (the file before the fix)")
old = subprocess.run(["git", "show", "bdfa205:results/blind/wti-fund-like.csv"], capture_output=True, text=True, check=True).stdout      # before the fix
f = pd.read_csv(io.StringIO(old), parse_dates=["Date"], index_col=0).Price; days = f.index
near = H.nearest_workday


class Exchange(H.AbstractHolidayCalendar):
    rules = [H.Holiday("new year", month=1, day=1, observance=H.sunday_to_monday), H.USMartinLutherKingJr, H.USPresidentsDay, H.GoodFriday, H.USMemorialDay,
             H.Holiday("4 july", month=7, day=4, observance=near), H.USLaborDay, H.USThanksgivingDay, H.Holiday("christmas", month=12, day=25, observance=near),
             H.Holiday("juneteenth", month=6, day=19, start_date="2022-01-01", observance=near)]


real = pd.bdate_range("1985-01-02", "2024-05-31").difference(Exchange().holidays("1985", "2025"))


def last_days(cal):
    out = {}
    for m in pd.period_range(days[0], days[-1], freq="M"):
        d = pd.Timestamp(m.year, m.month, 25); before = cal[cal < (d if d in cal else cal[cal < d][-1])]
        if len(before) >= 3:
            out[m] = before[-3]
    return out


filed, true = last_days(days), last_days(real); wrong = [str(m) for m in filed if m in true and filed[m] != true[m]]
after = lambda x: {days[i] for i in (days.searchsorted(d, side="right") for d in x.values()) if i < len(days)}  # noqa: E731
print(f"   {len(wrong)} of {len(filed)} months differ, {sum(w < '2007' for w in wrong)} of them before 2007; since then: {[w for w in wrong if w >= '2007']}")
t = pd.read_csv("results/arena/train2.csv", index_col=0); r = 1 + f.pct_change().fillna(0); gap = pd.Series(t.gap.to_numpy(), days[:len(t)])
a, b = after(filed), after(true); c = r.copy()
for d in (a - b) & set(gap.index):
    c[d] *= 1 + gap[d]
for d in (b - a) & set(gap.index):
    c[d] /= 1 + gap[d]
y = lambda x: x[gap.index].prod() ** (252 / len(gap)) - 1  # noqa: E731
print(f"   1985 to 2016, holding a year: as filed {y(r):.2%}, with the dates put right {y(c):.2%}")
now = pd.read_csv("results/blind/wti-fund-like.csv", parse_dates=["Date"], index_col=0).Price; n = 1 + now.pct_change().fillna(0)
print(f"   the file on main now: {y(n):.2%}; biggest difference from my own correction on any day: {(n - c)[gap.index].abs().max():.4%}")
