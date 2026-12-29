import numpy as np, pandas as pd

GAP, FULL, DAYS = 0.0, 0.0, 10

def avg(d, k, names=("crude", "gasoline", "diesel")):
    return d[[f"{n}_stock:{k}" for n in names]].mean(axis=1)   # mean of whatever exists that day

def wish(d):
    g = d["gap"].rolling(DAYS, min_periods=1).mean()
    # gap decides; tanks tilt the bar: fuller diesel tanks need a better gap
    return (g < GAP + 0.005 - 0.005 * d['diesel_stock:level'].fillna(0).clip(-2, 2)).astype(float)
