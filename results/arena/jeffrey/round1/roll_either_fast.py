import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    # the better of the two reasons counts: switch is paid, or the gap is shrinking versus 3 months ago
    m = g.rolling(10, min_periods=5).mean()
    level = ((0.01 - m) / 0.02).clip(0, 1)
    easing = ((m.shift(60) - m) / 0.01).clip(0, 1)
    return np.maximum(level, easing).mul(4).round() / 4
