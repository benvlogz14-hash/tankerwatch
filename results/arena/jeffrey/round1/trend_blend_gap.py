def wish(d):
    p = d["price"]
    v = sum((p > p.shift(n)).astype(float) for n in (20, 60, 120, 250)) / 4
    return v * (d["gap"].rolling(20).mean() < 0)
