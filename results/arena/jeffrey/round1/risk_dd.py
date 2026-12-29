"""Out when 15% below 6m high until above 50d mean"""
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
    off = p < .85 * p.rolling(126, min_periods=20).max(); up = p > p.rolling(50, min_periods=20).mean()
    return band(((~off) | up).astype(float))
