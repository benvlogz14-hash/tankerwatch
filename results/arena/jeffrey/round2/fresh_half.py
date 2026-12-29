"""none: out, one: half, two or more: full"""
def wish(d):
    g = d["gap"].rolling(5, min_periods=1).mean()
    cheap = (g < 0).astype(float)                      # switching months pays
    easing = (g < g.shift(60)).astype(float)           # and is getting cheaper than 60 days ago
    busy = (d["refining:month"].ffill().rolling(40, min_periods=5).mean() > 0).astype(float)
    n = cheap + easing + busy
    return (n / 2).clip(upper=1)
