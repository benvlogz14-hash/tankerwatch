def wish(d):
    p = d["price"]
    return (p > p.shift(250)).astype(float)
