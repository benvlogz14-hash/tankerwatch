import numpy as np, pandas as pd
def wish(d):
    m = pd.concat([d[c+":month"].ffill().rolling(40, min_periods=5).mean() for c in ("refining","use")], axis=1).mean(axis=1)
    return ((m > 0).astype(float) + (d.price > d.price.rolling(120, min_periods=20).mean())) / 2
