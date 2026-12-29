import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    m = g.rolling(10, min_periods=5).mean()
    return (m < g.rolling(120, min_periods=60).mean()).astype(float)
