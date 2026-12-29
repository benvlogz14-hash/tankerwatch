"""Vol target only above 100d mean"""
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
    return band((.25 / vol).clip(upper=1) * (p > p.rolling(100, min_periods=50).mean()))
