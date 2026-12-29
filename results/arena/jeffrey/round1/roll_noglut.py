import numpy as np

def wish(d):
    g, p = d["gap"], d["price"]
    return (g.rolling(20, min_periods=5).mean() < 0.015).astype(float)
