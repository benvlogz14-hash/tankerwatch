import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(10, min_periods=5).mean()
    r = 1 - m.rolling(500, min_periods=120).rank(pct=True)
    return (1.5 * r).clip(0, 1).mul(4).round() / 4
