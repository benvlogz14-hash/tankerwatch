"""Hold a quarter only while the price is 7% under its half-year high AND has made a new quarter low in the last two months (a fall not yet settled)."""
def wish(d):
    p = d["price"]
    fallen = p < 0.93 * p.rolling(126, min_periods=1).max()
    new_low = (p <= p.rolling(63, min_periods=1).min()).astype(float)
    unsettled = new_low.rolling(42, min_periods=1).max() > 0
    return 1.0 - 0.75 * (fallen & unsettled).astype(float)
