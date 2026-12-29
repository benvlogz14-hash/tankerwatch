"""Always a quarter in oil; gap, trend and storage decide the rest; smaller when daily swings exceed 2%"""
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
    s, v = parts(d)
    return band((0.25 + 0.75 * s[['gap', 'trend', 'storage']].mean(axis=1)) * (0.02 / v).clip(upper=1))
