"""Learn every day, blind: thousands of strategies and a next-day model on real old oil prices.

    python -m tankerwatch.research.learner results/blind/wti-daily.csv results/blind/brent-daily.csv --out results/blind/learner.json

For every day the learners know only prices up to the day before. Three learners, fixed before the first run:
  best    follows whichever strategy has earned most so far
  crowd   averages the 5 % of strategies with the steadiest past (the main one)
  model   ridge regression, refitted every 21 days on all earlier days, that guesses the next day's move
Rules as in the app: oil fund only, never short, never borrow, 0.15 % cost on every dollar traded. "hindsight" is the
strategy that turned out best over the whole period: nobody could have known it, it only shows what cheating looks like.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

COST, FIRST = 0.0015, 750        # cost per dollar traded; days of learning before the first test (about 3 years)


def strategies(p: np.ndarray) -> tuple[np.ndarray, list[str]]:
    """Wanted share of the money in oil (0..1), one column per strategy. Row t uses prices up to and including day t."""
    s = pd.Series(p); r = np.log(s).diff(); cols: list[np.ndarray] = []; names: list[str] = []
    vol = r.rolling(20).std() * np.sqrt(252)
    calm = {"all": pd.Series(1.0, s.index), "vol20": (0.20 / vol).clip(0, 1), "vol35": (0.35 / vol).clip(0, 1), "calm": (vol < vol.rolling(250).median()).astype(float)}
    base: dict[str, pd.Series] = {}
    for n in (3, 5, 10, 20, 40, 60, 90, 120, 180, 250):
        m = s / s.shift(n) - 1; z = m / (r.rolling(60).std() * np.sqrt(n))
        for k in (-1.0, -0.5, 0.0, 0.5, 1.0):
            base[f"up{n}>{k}"] = (z > k).astype(float); base[f"dip{n}<{k}"] = (z < k).astype(float)
    for a in (5, 10, 20, 50):
        for b in (20, 50, 100, 200):
            if a < b:
                x = s.rolling(a).mean() > s.rolling(b).mean(); base[f"avg{a}/{b}"] = x.astype(float); base[f"anti{a}/{b}"] = (~x).astype(float)
    for n in (20, 55, 100, 200):
        base[f"high{n}"] = (s >= s.rolling(n).max() * 0.97).astype(float); base[f"low{n}"] = (s <= s.rolling(n).min() * 1.05).astype(float)
    trend = {"any": pd.Series(1.0, s.index), "above200": (s > s.rolling(200).mean()).astype(float), "below200": (s <= s.rolling(200).mean()).astype(float)}
    for bn, bv in base.items():
        for cn, cv in calm.items():
            for tn, tv in trend.items():
                for h in (1, 5, 15):
                    w = (bv * cv * tv).rolling(h).mean() if h > 1 else bv * cv * tv
                    cols.append(w.fillna(0).to_numpy()); names.append(f"{bn}|{cn}|{tn}|{h}")
    return np.column_stack(cols), names


def daily(w: np.ndarray, ret: np.ndarray) -> np.ndarray:
    """Daily result. The wish of day t is traded at the close of day t+1 and earns from there to day t+2: no peeking."""
    lag = np.zeros_like(w); lag[2:] = w[:-2]
    prev = np.zeros_like(lag); prev[1:] = lag[:-1]
    r = ret.reshape(-1, *([1] * (w.ndim - 1)))
    return lag * r - np.abs(lag - prev) * COST


def model_weight(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Next-day guess from past moves. Returns (wanted share, guess); guess[t] is about the move from t to t+1."""
    r = np.diff(np.log(p), prepend=np.log(p[0])); s = pd.Series(r)
    X = pd.concat([s.shift(k) for k in range(5)] + [s.rolling(n).sum() for n in (5, 10, 20, 60, 120, 250)] + [s.rolling(n).std() for n in (5, 20, 60)], axis=1).to_numpy()
    y = np.append(r[1:], np.nan); guess = np.full(len(p), np.nan)
    for t in range(FIRST - 21, len(p), 21):
        tr = np.arange(251, t - 1); A, b = X[tr], y[tr]; mu, sd = A.mean(0), A.std(0) + 1e-12
        A = (A - mu) / sd; c = np.linalg.solve(A.T @ A + 0.05 * len(tr) * np.eye(A.shape[1]), A.T @ (b - b.mean()))
        guess[t:t + 21] = (X[t:t + 21] - mu) / sd @ c + b.mean()
    return np.nan_to_num((guess > 0).astype(float)), guess


def run(csv: str, runs: int = 100) -> dict[str, Any]:
    d = pd.read_csv(csv); p = d["Price"].where(d["Price"] > 0).ffill().to_numpy(float)
    ret = np.append(0, p[1:] / p[:-1] - 1); n = len(p)
    W, names = strategies(p); D = daily(W, ret); L = np.log1p(np.maximum(D, -0.99))
    size = (n - FIRST) // runs; first = n - size * runs; best, crowd = np.zeros(n), np.zeros(n); picked = []
    for k in range(runs):                                  # after every run its results join what is known
        a = first + k * size; z = a + size
        past = L[250:a - 1]; total = past.sum(0); i = int(total.argmax()); steady = past.mean(0) / (past.std(0) + 1e-9)
        top = np.argsort(-steady)[:len(names) // 20]; best[a:z], crowd[a:z] = W[a:z, i], W[a:z][:, top].mean(1); picked.append(names[i])
    mw, guess = model_weight(p); hold = np.ones(n)
    res = {"best": daily(best, ret), "crowd": daily(crowd, ret), "model": daily(mw, ret), "holding": daily(hold, ret),
           "hindsight": D[:, int(L[first:].sum(0).argmax())]}
    # same days for everyone; positions from the learning period are not carried in
    out: dict[str, Any] = {"csv": Path(csv).name, "strategies": len(names), "runs": runs, "days_each": size, "from": d["Date"][first], "to": d["Date"][n - 1],
                           "picked": picked, "hindsight_name": names[int(L[first:].sum(0).argmax())], "every": {}, "summary": {}}
    years = (pd.Timestamp(d["Date"][n - 1]) - pd.Timestamp(d["Date"][first])).days / 365.25
    dates = pd.to_datetime(d["Date"][first:])
    for k, v in res.items():
        v = v[first:]; per = np.prod(1 + v.reshape(runs, size), 1) - 1; eq = np.cumprod(1 + v); yr = (1 + pd.Series(v, dates)).groupby(dates.dt.year.values).prod() - 1
        out["every"][k] = [round(float(x), 5) for x in per]
        out["summary"][k] = {"runs_in_profit": int((per > 0).sum()), "runs_20pct": int((per >= 0.2).sum()), "median_run": float(np.median(per)), "a_year": float(eq[-1] ** (1 / years) - 1),
                             "ten_dollars": float(10 * eq[-1]), "worst_fall": float((1 - eq / np.maximum.accumulate(np.append(1, eq))[1:]).max()), "years_20pct": int((yr >= 0.2).sum()), "years": len(yr),
                             "worst_run": float(per.min()), "best_run": float(per.max())}
    g, move = guess[first:n - 1], np.sign(ret[first + 1:]); ok = move != 0
    out["next_day"] = {"right": float((np.sign(g)[ok] == move[ok]).mean()), "always_up": float((move[ok] > 0).mean()), "days": int(ok.sum())}
    return out


def main() -> None:
    a = argparse.ArgumentParser(); a.add_argument("csv", nargs="+"); a.add_argument("--runs", type=int, default=100); a.add_argument("--out"); a = a.parse_args()
    allr = [run(c, a.runs) for c in a.csv]
    if a.out:
        Path(a.out).write_text(json.dumps(allr))
    for o in allr:
        print(f"\n{o['csv']}: {o['strategies']} strategies, {o['runs']} blind runs of {o['days_each']} days, {o['from']} to {o['to']}")
        print("            profit  20%+   middle  a year   $10 ->  worst fall  years 20%+")
        for k, s in o["summary"].items():
            print(f"{k:10} {s['runs_in_profit']:6} {s['runs_20pct']:6} {s['median_run']:8.1%} {s['a_year']:7.1%} {s['ten_dollars']:8.2f} {s['worst_fall']:9.0%} {s['years_20pct']:6}/{s['years']}")
        print("next day right:", f"{o['next_day']['right']:.1%}", "| always saying up:", f"{o['next_day']['always_up']:.1%}", "| hindsight pick:", o["hindsight_name"])


if __name__ == "__main__":
    main()
