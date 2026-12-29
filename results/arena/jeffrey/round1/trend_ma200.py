def wish(d):
    p = d["price"]
    return (p > p.rolling(200).mean()).astype(float)
