"""Fresh weekly flow news (imports, exports, output, refining, use) moves price, so stay in oil unless it clearly says plenty."""
import pandas as pd, numpy as np

SIGN = {'imports': -1, 'exports': 1, 'production': -1, 'refining': 1, 'use': 1}


def wish(d):
    x = pd.DataFrame({f"{s}:{k}": d[f"{s}:{k}"] * v for s, v in SIGN.items() for k in ("surprise", "month")})
    score = x.mean(axis=1)                       # equal weights, only the series that exist that day
    w = (score > -0.2).astype(float)
    return w.where(score.notna(), 0.5).to_numpy()   # no numbers yet: half
