"""Oil moves tend to persist, so hold more when more of the 1-month, 3-month and 1-year trends are up, and less when daily swings are large."""
import numpy as np


def wish(d):
    p = d["price"]; r = p.pct_change().fillna(0)
    t = sum((p > p.shift(n)).astype(float).where(p.shift(n).notna()) for n in (20, 60, 250)) / 3
    t = (t * 1.5).clip(upper=1)
    vol = r.rolling(40, min_periods=20).std() * np.sqrt(252)
    w = t * (0.4 / vol).clip(upper=1)
    return w.rolling(10, min_periods=1).mean().fillna(0).clip(0, 1).to_numpy()
