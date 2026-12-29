import numpy as np
def wish(d):
    p = d["price"]
    v = sum((p > p.shift(n)).astype(float) for n in (20, 60, 120, 250)) / 4
    vol = p.pct_change().rolling(60).std() * np.sqrt(252)
    return (v * (d["gap"].rolling(20).mean() < 0) * (0.30 / vol).clip(upper=1)).fillna(0)
