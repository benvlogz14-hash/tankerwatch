def wish(d):
    p = d["price"]
    return ((p > p.rolling(100).mean()) & (d["gap"].rolling(20).mean() < 0)).astype(float)
