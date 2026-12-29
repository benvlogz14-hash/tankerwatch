def wish(d):
    return (d["gap"].rolling(20).mean() < 0).astype(float)
