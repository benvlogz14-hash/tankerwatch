"""What does oil do in the hours and days after a shock? Short trades only: in after the event, out 1 to 5 days (or 1 to 6 hours) later.

DAYS, USO since April 2006. The event is known at the close, the trade starts at the NEXT open and ends at a close. Shocks:
  fell hard / rose hard: a day of more than 2 usual daily swings (the 60 days before)
  gap down / gap up: the open is more than 1 usual swing away from the last close; in at the CLOSE of that day
  world news: the daily geopolitical-risk index above 95 % of its last 250 days; in at the open two days later, because the index comes later
HOURS, USO, the last 730 days: an hour of more than 3 usual hourly swings (the 100 hours before), in at that hour's close.
Cost 0.15 % each way. "Falls" shows what betting on a fall would have made. That is NOT allowed by the founders' rule R1; it is only counted here.
A trade idea SURVIVES, fixed before the first run: average gain after cost above zero in BOTH halves of the years, and better than 99 of 100 sets of random days in both halves (99, not 95, because 50 ideas are tried).
python shocks.py FOLDER   (uso_d.json, uso_h.json, gpr.xls)"""
import json
import sys

import numpy as np
import pandas as pd

F = sys.argv[1]
ROUND_TRIP = 0.003
rng = np.random.default_rng(14)


def bars(name, daily):
    x = json.load(open(f"{F}/{name}"))["chart"]["result"][0]
    q = x["indicators"]["quote"][0]
    d = pd.DataFrame({k: q[k] for k in ("open", "close")}, pd.to_datetime(x["timestamp"], unit="s"), dtype=float).dropna()
    if daily:
        d.index = d.index.normalize()
    return d[~d.index.duplicated(keep="last")]


def study(title, trades, gains):
    """trades: name -> true/false per bar; gains: name -> gain before cost if the trade is started because of that bar."""
    survivors = 0
    print(f"\n{title}\n{'event':16}{'held':>8}{'bets on':>9}{'trades':>8}{'won':>6}{'each, after cost':>18}{'first half':>12}{'second half':>12}{'beats luck':>14}")
    for event, on in trades.items():
        for held, gain in gains[event].items():
            ok = np.isfinite(gain)
            half = np.arange(len(gain)) < len(gain) // 2
            for side, sign in (("rises", 1), ("falls", -1)):
                g = sign * gain - ROUND_TRIP
                pick = np.flatnonzero(on & ok)
                if len(pick) < 30:
                    continue
                means, luck = [], []
                for part in (half, ~half):
                    mine = g[on & ok & part]
                    pool = g[ok & part]
                    random = rng.choice(pool, (1000, len(mine))).mean(1)
                    means.append(mine.mean())
                    luck.append((random < mine.mean()).mean())
                good = min(means) > 0 and min(luck) >= 0.99
                survivors += good
                print(f"{event:16}{held:>8}{side:>9}{len(pick):8}{(g[pick] > 0).mean():6.0%}{g[pick].mean():18.2%}{means[0]:12.2%}{means[1]:12.2%}{luck[0]:8.0%}{luck[1]:6.0%}{'  SURVIVES' if good else ''}")
    print("survivors:", survivors)


d = bars("uso_d.json", True)
move = d.close.pct_change()
usual = move.rolling(60).std().shift(1)
gap = d.open / d.close.shift(1) - 1
news = pd.read_excel(F + "/gpr.xls", usecols=["date", "GPRD"]).set_index("date").GPRD
news = (news > news.rolling(250).quantile(0.95)).reindex(d.index).fillna(False).to_numpy(bool)
o, c = d.open.to_numpy(), d.close.to_numpy()


def later(x, k):
    return np.concatenate([x[k:], np.full(k, np.nan)])


next_open = {f"{k} day{'s' * (k > 1)}": later(c, k) / later(o, 1) - 1 for k in (1, 3, 5)}
same_close = {f"{k} day{'s' * (k > 1)}": later(c, k) / c - 1 for k in (1, 3, 5)}
two_later = {f"{k} day{'s' * (k > 1)}": later(c, k + 1) / later(o, 2) - 1 for k in (1, 3, 5)}
events = {"fell hard": (move < -2 * usual).to_numpy(), "rose hard": (move > 2 * usual).to_numpy(),
          "gap down": (gap < -usual).to_numpy(), "gap up": (gap > usual).to_numpy(), "world news": news}
study(f"DAYS, USO {d.index[0].date()} to {d.index[-1].date()}", events,
      {"fell hard": next_open, "rose hard": next_open, "gap down": same_close, "gap up": same_close, "world news": two_later})

h = bars("uso_h.json", False)
move = h.close.pct_change()
usual = move.rolling(100).std().shift(1)
c = h.close.to_numpy()
hours = {f"{k} hour{'s' * (k > 1)}": later(c, k) / c - 1 for k in (1, 3, 6)}
study(f"HOURS, USO {h.index[0].date()} to {h.index[-1].date()}", {"fell hard": (move < -3 * usual).to_numpy(), "rose hard": (move > 3 * usual).to_numpy()},
      {"fell hard": hours, "rose hard": hours})
