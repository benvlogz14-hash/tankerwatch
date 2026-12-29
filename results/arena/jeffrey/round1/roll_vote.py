import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(20, min_periods=5).mean()
    up = p > p.rolling(120, min_periods=60).mean()
    return ((m < 0).astype(float) + up) / 2
