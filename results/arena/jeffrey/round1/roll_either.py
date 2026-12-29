import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(20, min_periods=5).mean()
    return ((m < 0) | (m < m.shift(60) - 0.005)).astype(float)
