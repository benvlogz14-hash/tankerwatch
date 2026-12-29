import numpy as np, pandas as pd
def wish(d):
    g=lambda c: d[c+":month"].ffill().rolling(40, min_periods=5).mean()
    x=g("refining")+g("use").fillna(0)-g("imports").fillna(0)-g("production").fillna(0)
    return ((x > 0).astype(float) + (d.price > d.price.rolling(120, min_periods=20).mean())) / 2
