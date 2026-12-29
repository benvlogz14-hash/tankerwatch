def wish(d):
    p = d["price"]
    return ((p > p.shift(60)).astype(float) + (p > p.shift(250)) + (d["gap"].rolling(20).mean() < 0)) / 3
