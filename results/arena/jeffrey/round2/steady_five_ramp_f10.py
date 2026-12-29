"""Five votes: 1 or fewer a tenth, 4 or more full"""
FAST, SLOW, GAP, REF, FLOOR = 60, 250, 20, 40, 0.1


def wish(d):
    p, g = d["price"], d["gap"].rolling(GAP, min_periods=5).mean()
    votes = [p > p.shift(FAST), p > p.shift(SLOW)]                       # 3-month and 1-year trend
    level, easing = g < 0, g < g.shift(FAST)                             # switching pays; the gap is easing versus 3 months ago
    busy = d["refining:month"].ffill().rolling(REF, min_periods=5).mean() > 0   # refineries busier than usual
    votes += [level, easing, busy]
    s = sum(v.astype(float) for v in votes) / len(votes)
    return FLOOR + (1 - FLOOR) * ((s - 0.2) / 0.6).clip(0, 1)
