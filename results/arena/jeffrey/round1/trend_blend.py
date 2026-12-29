def wish(d):
    p = d["price"]
    return sum((p > p.shift(n)).astype(float) for n in (20, 60, 120, 250)) / 4
