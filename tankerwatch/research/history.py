"""Did real tanker traffic or US oil stocks help time oil in the past? Three guesses, fixed before the first run.

    python -m tankerwatch.research.history results/blind/wti-daily.csv --ships daily.csv --stocks results/blind/eia-weekly.csv

Ships:  daily.csv from github.com/datasets/shipping-chokepoints (IMF PortWatch, 28 sea passages, from 2019). The IMF asks
        for written permission before commercial use, so the file is not kept in this repo.
Stocks: US crude stocks without the reserve, weekly from 1982 (US EIA, public domain): ``crude_stock`` in eia-weekly.csv.
Run it on results/blind/wti-fund-like.csv as well: that is closer to what an oil fund earns than the physical price.

The guesses. Each one holds oil when supply looks low and cash otherwise; never short, never borrowed:
  ships_all     tanker cargo through all passages, last 7 days, is below its average of the 60 days before
  ships_hormuz  the same for the Strait of Hormuz only
  stocks        the 4-week change in stocks is below the usual change for that time of year (earlier years only, at least 5)
Ship data counts as known 10 days later and stocks 7 days after the week they describe, because both are published late.
Trades happen at the close after that and cost 0.15 %. Data after 30 September 2026 is left out to keep replays blind.

"luck" is the share of 2,000 time-shifted copies of the same signal that did at least as well: same trades, same time in oil,
wrong dates. Three guesses are tried, so only a value under 0.017 (0.05 / 3) would count as evidence.
"""
from __future__ import annotations

import argparse
from typing import Any

import numpy as np
import pandas as pd

COST, END, GUESSES = 0.0015, "2026-09-30", 3


def ship_signal(tonnes: pd.Series, late: int = 10) -> pd.Series:
    """Above zero = less oil moving than usual. Indexed by the day it is known."""
    s = tonnes.asfreq("D").rolling(7).mean()
    base = s.shift(7)
    z = -(s - base.rolling(60).mean()) / base.rolling(60).std()
    z.index = z.index + pd.Timedelta(days=late)
    return z.dropna()


def stock_signal(stocks: pd.Series, late: int = 7) -> pd.Series:
    """Above zero = stocks fell more (or rose less) than usual for the time of year, judged by earlier years only."""
    ch = stocks.diff(4).dropna()
    week = np.minimum(ch.index.isocalendar().week.to_numpy(int), 52)
    usual = ch.groupby(week).transform(lambda x: x.expanding(5).mean().shift(1))
    out = -(ch - usual)
    out.index = out.index + pd.Timedelta(days=late)
    return out.dropna()


def judge(price: pd.Series, signal: pd.Series, shifts: int = 2000, seed: int = 0) -> dict[str, Any]:
    p = price[price > 0]
    x = signal.reindex(signal.index.union(p.index)).ffill().reindex(p.index).dropna()
    p = p.reindex(x.index)
    ret = p.pct_change().fillna(0.0).to_numpy()
    want = (x.to_numpy() > 0).astype(float)

    def grow(w: np.ndarray) -> float:
        held = np.concatenate([[0.0, 0.0], w[:-2]])         # known on day t, traded at the close of t+1, earns from t+2
        r = held * ret - np.abs(np.diff(held, prepend=0.0)) * COST
        return float(np.log1p(r).sum())

    got = grow(want)
    rng = np.random.default_rng(seed)
    turned = np.array([grow(np.roll(want, k)) for k in rng.integers(60, len(want) - 60, shifts)])
    half = len(want) // 2
    parts = []
    for a, b in ((0, half), (half, len(want))):
        held = np.concatenate([[0.0, 0.0], want[:-2]])
        r = held * ret - np.abs(np.diff(held, prepend=0.0)) * COST
        parts.append((float(10 * np.prod(1 + r[a:b])), float(10 * np.prod(1 + ret[a:b]))))
    return {"from": str(p.index[0].date()), "to": str(p.index[-1].date()), "days": len(p), "ten": 10 * float(np.exp(got)),
            "holding": 10 * float(np.prod(1 + ret)), "in_oil": float(want.mean()), "luck": float((1 + (turned >= got).sum()) / (shifts + 1)),
            "halves": parts}


def load(prices: str, ships: str | None, stocks: str | None) -> tuple[pd.Series, dict[str, pd.Series]]:
    d = pd.read_csv(prices, parse_dates=["Date"]).set_index("Date")["Price"].astype(float).loc[:END]
    out: dict[str, pd.Series] = {}
    if ships:
        s = pd.read_csv(ships, parse_dates=["date"], usecols=["date", "chokepoint", "tanker_tonnes"])
        s = s[s["date"] <= END]
        out["ships_all"] = ship_signal(s.groupby("date")["tanker_tonnes"].sum())
        out["ships_hormuz"] = ship_signal(s[s["chokepoint"] == "Strait of Hormuz"].set_index("date")["tanker_tonnes"])
    if stocks:
        out["stocks"] = stock_signal(pd.read_csv(stocks, parse_dates=["Date"]).set_index("Date")["crude_stock"].dropna().astype(float).loc[:END])
    return d, out


def main() -> None:
    a = argparse.ArgumentParser(); a.add_argument("prices"); a.add_argument("--ships"); a.add_argument("--stocks"); a = a.parse_args()
    price, signals = load(a.prices, a.ships, a.stocks)
    print("guess         from        to            $10 ->  holding  in oil   luck   first half (holding)  second half (holding)")
    for name, sig in signals.items():
        r = judge(price, sig); (a1, h1), (a2, h2) = r["halves"]
        print(f"{name:13} {r['from']}  {r['to']} {r['ten']:9.2f} {r['holding']:8.2f} {r['in_oil']:7.0%} {r['luck']:6.3f} {a1:12.2f} ({h1:.2f}) {a2:14.2f} ({h2:.2f})")
    print(f"evidence needs luck under {0.05 / GUESSES:.3f}")


if __name__ == "__main__":
    main()
