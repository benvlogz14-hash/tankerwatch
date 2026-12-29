"""Quarter always; four votes: paid, easing, busy, price above 60 days ago"""
import numpy as np, pandas as pd
G, E, R, F = 10, 60, 40, .25   # gap smoothing, easing look-back, refining smoothing, floor


def wish(d):
    g = d["gap"].rolling(G, min_periods=1).mean()
    paid, easing = (g < 0).astype(float), (g < g.shift(E)).astype(float)
    ref = d["refining:level"].ffill().rolling(R, min_periods=5).mean()
    busy = (ref > 0).astype(float); trend = (d.price > d.price.shift(60)).astype(float)
    return F + (1 - F) * (paid + easing + busy + trend) / 4
