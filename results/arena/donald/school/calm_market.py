"""Hold less when prices swing more than is normal for this market, in either direction. Price only: no trend, no weekly numbers.

Share = (usual squared daily move over 1000 days / squared daily move over the past 10, 20 or 40 days), squared, capped at 1,
averaged over the three short windows. Grown from ``calm_down_days``: shorter windows, all moves instead of falls only, a firmer cut.
"""


def wish(d):
    move = d["price"].pct_change() ** 2
    parts = [((move.rolling(1000, min_periods=n).mean() / move.rolling(n).mean()).clip(0, 1) ** 2) for n in (10, 20, 40)]
    return (sum(parts) / 3).fillna(0)
