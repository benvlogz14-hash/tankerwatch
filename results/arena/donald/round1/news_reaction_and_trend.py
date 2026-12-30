"""Same news-reaction signal for half the money; the other half is held only above the 100-day average price, so one signal is not everything."""
import numpy as np, pandas as pd

def wish(d):
    p = d["price"]
    vol = p.pct_change().rolling(60, min_periods=20).std()
    crude = d["crude_stock:surprise"]
    released = crude.notna() & (crude != crude.shift())          # first day a new weekly number shows
    news = -d[["crude_stock:surprise", "gasoline_stock:surprise", "diesel_stock:surprise"]].mean(axis=1)  # + is good for price
    move = (p / p.shift(5) - 1) / (vol * np.sqrt(5))             # the week's price move in usual-sized units
    judged = released.shift(4, fill_value=False)                 # read it 4 days after the release
    e = pd.DataFrame({"move": move, "news": news.shift(4)})[judged].dropna()
    score = (e["move"] - 0.5 * e["news"]).rolling(3).mean()      # price did better than the news says
    state = (score > 0).astype(float).where(score.notna())
    out = state.reindex(d.index).ffill().fillna(1.0)             # no weekly data yet: just hold
    up = (p > p.rolling(100).mean()).astype(float)
    return (0.5 * out + 0.5 * up).to_numpy()
