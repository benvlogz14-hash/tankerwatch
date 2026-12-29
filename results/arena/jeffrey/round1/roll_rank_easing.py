import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    # cheap against its own two years, or shrinking versus 3 months ago
    m = g.rolling(20, min_periods=5).mean()
    r = 1 - m.rolling(500, min_periods=120).rank(pct=True)
    easing = ((m.shift(60) - m) / 0.01).clip(0, 1)
    return np.maximum(r, easing).mul(4).round() / 4
