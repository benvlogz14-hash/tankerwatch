import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    # half on the level (is the switch paid or costly), half on the direction (is the gap shrinking versus 3 months ago)
    m = g.rolling(20, min_periods=5).mean()
    level = ((0.01 - m) / 0.02).clip(0, 1)
    easing = ((m.shift(60) - m + 0.01) / 0.02).clip(0, 1)
    return ((level + easing) / 2).mul(4).round() / 4
