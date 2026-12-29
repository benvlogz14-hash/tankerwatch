"""After the fund makes a new quarter low, falls tend to continue and be violent, so hold only a quarter until two months pass without another."""
def wish(d):
    p = d["price"]
    new_low = (p <= p.rolling(63, min_periods=1).min()).astype(float)
    unsettled = new_low.rolling(42, min_periods=1).max()
    return 1.0 - 0.75 * unsettled
