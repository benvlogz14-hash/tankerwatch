import numpy as np, pandas as pd

GAP, FULL, DAYS = 0.0, 0.0, 10

def avg(d, k, names=("crude", "gasoline", "diesel")):
    return d[[f"{n}_stock:{k}" for n in names]].mean(axis=1)   # mean of whatever exists that day

def wish(d):
    g = d["gap"].rolling(DAYS, min_periods=1).mean()
    return (~((g > GAP) & (d['diesel_stock:level'] > FULL))).astype(float)
