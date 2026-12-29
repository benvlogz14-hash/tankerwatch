import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(20, min_periods=5).mean()
    return ((0.01 - m) / 0.02).clip(0, 1).mul(4).round() / 4
