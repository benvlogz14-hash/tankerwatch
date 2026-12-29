"""Hold oil while the price trend or the futures curve supports it, buy back after a deep fall only once it calms, and hold less when swings are large."""
import pandas as pd


def wish(d):
    p = d["price"]
    ma = lambda n: p.rolling(n, min_periods=n // 2).mean()
    vol = lambda n: p.pct_change().rolling(n, min_periods=10).std() * 252 ** 0.5
    trend = p > ma(150)                                                   # leave a long decline
    curve = d["gap"].rolling(5, min_periods=1).mean() < 0.0025            # monthly switch costs little or pays
    deep = p < p.rolling(250, min_periods=20).max() * 0.7                 # 30 % or more below the year's high
    rebound = deep & (p > ma(20)) & (vol(20) < vol(60))                   # turning up and calming: return early
    size = (0.40 / vol(40)).clip(0, 1).fillna(1)
    return ((0.5 * trend + 0.5 * curve + 0.5 * rebound).clip(0, 1) * size).fillna(0)
