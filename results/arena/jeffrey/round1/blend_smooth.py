"""Gap size and trend size, both graded instead of yes/no, averaged; smaller when swings exceed 2%"""
import numpy as np, pandas as pd
T, V, B = 120, 20, 0.25   # trend days, swing days, trade band


def parts(d):
    p = d["price"]; r = p.pct_change()
    ok = lambda x, y: y.where(x.notna())
    s = pd.DataFrame(index=d.index)
    s["gap"] = (d["gap"].rolling(5).mean() < 0).astype(float)
    m = p.rolling(T).mean(); s["trend"] = ok(m, (p > m).astype(float))
    lv = d["crude_stock:level"].ffill(); mo = d["crude_stock:month"].ffill()
    s["storage"] = ok(lv, ((lv < 0).astype(float) + (mo < 0).astype(float)) / 2)
    v = r.rolling(V).std(); u = v.rolling(500, min_periods=120).median()
    s["swings"] = ok(u, (v < u).astype(float))
    return s, v


def band(w):
    out, h = [], 0.0
    for x in np.nan_to_num(w):
        if abs(x - h) >= B - 1e-9: h = x
        out.append(h)
    return np.array(out)


def wish(d):
    p = d['price']; vm = d['price'].pct_change().rolling(V).std()
    gap = (0.5 - d['gap'].rolling(5).mean() / 0.04).clip(0, 1)
    tr = (0.5 + (p / p.rolling(T).mean() - 1) / 0.2).clip(0, 1)
    return band((gap + tr) / 2 * (0.02 / vm).clip(upper=1))
