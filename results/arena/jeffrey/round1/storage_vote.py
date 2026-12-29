import numpy as np, pandas as pd

def avg(d, k, names=("crude", "gasoline", "diesel")):
    return d[[f"{n}_stock:{k}" for n in names]].mean(axis=1)   # mean of whatever exists that day

def wish(d):
    g = d["gap"].rolling(10, min_periods=1).mean()
    a = (g < 0).astype(float); b = (~(avg(d,'month') > 0)).astype(float); c = (~(avg(d,'level') > 0)).astype(float)
    return (a + b + c) / 3
