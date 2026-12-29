"""Refineries running harder than usual = real demand for crude. Held with price trend; settings averaged, not picked."""
import numpy as np


def wish(d):
    ref = lambda c, w: (d["refining:" + c].ffill().rolling(w, min_periods=5).mean() > 0).astype(float)
    busy = sum(ref(c, w) for c in ("surprise", "month", "level") for w in (40, 60)) / 6
    trend = sum((d.price > d.price.rolling(n, min_periods=20).mean()).astype(float) for n in (80, 120, 200)) / 3
    return np.maximum(busy, trend)
