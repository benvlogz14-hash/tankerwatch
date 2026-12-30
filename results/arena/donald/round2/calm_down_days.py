"""Hold less oil when recent falls are wilder than is normal for this fund: falling-day storms cluster and have paid poorly for their risk.

Share = (average squared down-day move over the past 1000 days) / (same over the past 40, 60 or 120 days), capped at 1,
averaged over the three short windows. No trend, no weekly numbers. Not proven: see the scores before trusting it.
"""
import pandas as pd


def wish(d):
    down = d["price"].pct_change().clip(upper=0) ** 2
    parts = [(down.rolling(1000, min_periods=n).mean() / down.rolling(n).mean()).clip(0, 1) for n in (40, 60, 120)]
    return (sum(parts) / 3).fillna(0)
