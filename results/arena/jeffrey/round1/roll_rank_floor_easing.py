import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(10, min_periods=5).mean()
    r = 1 - m.rolling(500, min_periods=120).rank(pct=True)
    easing = ((m.shift(60) - m) / 0.01).clip(0, 1)
    return np.maximum((1.5 * r).clip(0, 1), easing).mul(4).round() / 4
