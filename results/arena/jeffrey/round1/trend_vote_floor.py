def wish(d):
    p = d["price"]
    s = (p > p.shift(60)).astype(int) + (p > p.shift(250)).astype(int) + (d["gap"].rolling(20).mean() < 0).astype(int)
    return 0.25 + 0.75 * (s >= 2)
