"""Full when switch paid or gap easing; half when only refineries are busy"""
import numpy as np, pandas as pd
G, E, R, F = 10, 60, 40, .0   # gap smoothing, easing look-back, refining smoothing, floor


def wish(d):
    g = d["gap"].rolling(G, min_periods=1).mean()
    paid, easing = (g < 0).astype(float), (g < g.shift(E)).astype(float)
    ref = d["refining:level"].ffill().rolling(R, min_periods=5).mean()
    busy = (ref > 0).astype(float); trend = (d.price > d.price.shift(60)).astype(float)
    return np.maximum(np.maximum(paid, easing), .5 * busy)
