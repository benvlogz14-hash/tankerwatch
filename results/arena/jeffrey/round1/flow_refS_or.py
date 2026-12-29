import numpy as np, pandas as pd

def wish(d):
    m = lambda c, w: d[c].ffill().rolling(w, min_periods=5).mean()
    up = lambda n: (d.price > d.price.rolling(n, min_periods=20).mean()).astype(float)
    return np.maximum(m("refining:surprise", 40) > 0, up(120))
