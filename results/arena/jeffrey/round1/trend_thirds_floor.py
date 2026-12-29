# always keep a quarter in oil; three equal votes fill the rest: 3-month trend, 1-year trend, gap below 0
def wish(d):
    p = d["price"]
    s = (p > p.shift(60)).astype(float) + (p > p.shift(250)) + (d["gap"].rolling(20).mean() < 0)
    return 0.25 + 0.75 * s / 3
