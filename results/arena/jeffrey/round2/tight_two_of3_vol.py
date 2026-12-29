"""Full when two of three agree: switch paid, gap easing, refineries busy"""
import numpy as np, pandas as pd
G, E, R, F = 10, 60, 40, .25   # gap smoothing, easing look-back, refining smoothing, floor


def wish(d):
    g = d["gap"].rolling(G, min_periods=1).mean()
    paid, easing = (g < 0).astype(float), (g < g.shift(E)).astype(float)
    ref = d["refining:level"].ffill().rolling(R, min_periods=5).mean()
    busy = (ref > 0).astype(float); trend = (d.price > d.price.shift(60)).astype(float)
    v = d.price.pct_change().rolling(20).std()
    return (F + (1 - F) * (paid + easing + busy >= 2)) * (((0.025 / v).clip(upper=1) * 4).round() / 4).fillna(1)
