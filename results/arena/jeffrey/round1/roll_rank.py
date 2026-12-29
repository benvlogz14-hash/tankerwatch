import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(10, min_periods=5).mean()
    return (1 - m.rolling(500, min_periods=120).rank(pct=True)).mul(4).round() / 4
