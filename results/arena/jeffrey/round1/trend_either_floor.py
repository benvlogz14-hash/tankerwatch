# full unless the 200-day trend is down and the gap costs money; then a quarter
def wish(d):
    p = d["price"]
    good = (p > p.rolling(200).mean()) | (d["gap"].rolling(20).mean() < 0)
    return 0.25 + 0.75 * good
