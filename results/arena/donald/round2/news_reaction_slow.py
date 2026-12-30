"""When oil keeps trading better over the days around the weekly report than the stock news implies, buyers are stronger than the headlines: hold.

Weekly rows are those where the crude stock surprise changes (the table shows a report about a day after the price reacted to it).
reaction = price move over the SPAN days ending the day before, in units of its own 60-day volatility.
news     = minus the mean crude/gasoline/diesel stock surprise (a draw is good news).
signal   = average of (reaction - K*news) over the last N reports; positive = one vote to be in.
Position = share of votes over a few N and SPAN, so no single setting decides. Before any report exists: 200-day trend.
"""
import numpy as np
import pandas as pd

NS, SPANS, K, TREND = (8, 13, 26), (2, 3, 4), 0.5, False


def wish(d):
    p = d["price"]
    vol = p.pct_change().rolling(60, min_periods=20).std()
    c = d["crude_stock:surprise"]
    report = c.ne(c.shift()) & c.notna()
    news = -(d["crude_stock:surprise"].fillna(0) + d["gasoline_stock:surprise"].fillna(0) + d["diesel_stock:surprise"].fillna(0)) / 3
    up = (p > p.rolling(200, min_periods=100).mean()).astype(float)
    votes = []
    for span in SPANS:
        move = (p.shift(1) / p.shift(1 + span) - 1) / (vol.shift(1 + span) * span ** 0.5)
        x = (move - K * news)[report].dropna()
        for n in NS:
            sig = x.rolling(n, min_periods=1).mean().reindex(d.index).ffill()
            votes.append((sig > 0).astype(float))
    share = sum(votes) / len(votes)
    have = x.reindex(d.index).ffill().notna()
    w = share if not TREND else (share + up) / 2
    return w.where(have, up).to_numpy()
