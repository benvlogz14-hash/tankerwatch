"""Vol target scaled by share of 1,3,6,12m trends up"""
import numpy as np
import pandas as pd

def band(w, step=0.15):
    out, cur = [], 0.0
    for x in np.nan_to_num(np.asarray(w, float)):
        if abs(x - cur) >= step or (x == 0 and cur > 0): cur = x
        out.append(cur)
    return np.array(out)


def wish(d):
    p = d['price']; r = p.pct_change(); vol = r.ewm(halflife=20, min_periods=20).std() * 252 ** .5
    s = sum((p > p.shift(k)).astype(float) for k in (21, 63, 126, 252)) / 4
    return band((.30 / vol).clip(upper=1) * s, .2)
