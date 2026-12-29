"""Hold fully, but cut to a quarter while the fund pays to switch months (gap above 0),
unless oil tanks are draining clearly faster than usual for the season (then the glut is ending)."""
import numpy as np, pandas as pd

GAP, DRAIN, DAYS, FLOOR = 0.0, -0.5, 10, 0.25


def wish(d):
    gap = d["gap"].rolling(DAYS, min_periods=1).mean()
    month = d[[f"{n}_stock:month" for n in ("crude", "gasoline", "diesel")]].mean(axis=1)   # mean of whatever exists that day
    cut = (gap > GAP) & ~(month < DRAIN)
    return 1 - (1 - FLOOR) * cut
