"""Do weekly US oil stocks help the bot? A blind test, with every choice below fixed before the data was first opened.

    python -m tankerwatch.research.stocks results/blind/wti-daily.csv results/blind/eia-weekly.csv --out results/blind/stocks.json

The EIA counts stocks each Friday and publishes them the next Wednesday (Thursday after a holiday). Here a number is known
from the Thursday and traded a day later. For each series the bot sees three things: this week's change against the usual
change for that time of year (last 5 years), the level against the usual level, and the 4-week change.
  rule    no learning at all: in oil while crude stocks are below normal for the season, otherwise cash
  best    follows the stock strategy that has earned most so far
  crowd   averages the 5 % of stock strategies with the steadiest past (the main one)
  model   ridge regression on the stock numbers, refitted every 21 days, guessing the next 5 days
"luck": the same learners are run again with the stock history slid to the wrong years, many times. If the real data does
not beat most of those, the result is chance. The files hold today's numbers, so later corrections by the EIA are included.
"""
from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .learner import daily

FIRST, RUNS, LUCK = 1750, 100, 200          # about 7 years of learning before the first test
KNOWN_AFTER = pd.Timedelta(days=6)          # Friday count -> Thursday


def features(weekly: pd.DataFrame) -> pd.DataFrame:
    """Three standardised numbers per series and week, each from that week and earlier ones only."""
    out: dict[str, pd.Series] = {}
    for c in weekly.columns:
        x = np.log(weekly[c].where(weekly[c] > 0)); d = x.diff()
        usual_d = pd.concat([d.shift(52 * y) for y in range(1, 6)], axis=1).mean(axis=1, skipna=False)
        usual_x = pd.concat([x.shift(52 * y) for y in range(1, 6)], axis=1).mean(axis=1, skipna=False)
        for n, f in (("surprise", d - usual_d), ("level", x - usual_x), ("month", d.rolling(4).sum() - usual_d.rolling(4).sum())):
            out[f"{c}:{n}"] = (f / f.rolling(156, min_periods=52).std()).clip(-4, 4)
    return pd.DataFrame(out)


def on_days(feat: pd.DataFrame, dates: pd.DatetimeIndex) -> pd.DataFrame:
    """The newest published week on each trading day; nothing if it is over 3 weeks old."""
    f = feat.copy(); f.index = f.index + KNOWN_AFTER
    return f.reindex(dates, method="ffill", tolerance=pd.Timedelta(days=21))


GROUPS = {"storage": ["crude_stock", "gasoline_stock", "diesel_stock", "cushing_stock"],
          "movement": ["imports", "exports", "production", "refining", "use"], "everything": None}


def names(f: pd.DataFrame) -> list[str]:
    return [f"{c}|{'below' if b else 'above'}|{k}|{h}" for c in f.columns for k in (-1.0, -0.5, 0.0, 0.5, 1.0) for b in (1, 0) for h in (1, 5, 20)]


def strategies(f: pd.DataFrame) -> np.ndarray:
    cols = []
    for c in f.columns:
        for k in (-1.0, -0.5, 0.0, 0.5, 1.0):
            for x in ((f[c] < k), (f[c] > k)):
                x = (x & f[c].notna()).astype(float)
                cols += [x if h == 1 else x.rolling(h, min_periods=1).mean() for h in (1, 5, 20)]
    return np.column_stack(cols)


def model(f: pd.DataFrame, logp: np.ndarray) -> np.ndarray:
    X = f.fillna(0).to_numpy(); n = len(logp); y = np.full(n, np.nan); y[:-5] = logp[5:] - logp[:-5]; w = np.zeros(n)
    for t in range(FIRST - 21, n, 21):
        a, b = X[250:t - 5], y[250:t - 5]
        c = np.linalg.solve(a.T @ a + 0.05 * len(a) * np.eye(a.shape[1]), a.T @ (b - b.mean()))
        w[t:t + 21] = X[t:t + 21] @ c + b.mean() > 0
    return w


def trade(p: np.ndarray, f: pd.DataFrame) -> dict[str, np.ndarray]:
    ret = np.append(0, p[1:] / p[:-1] - 1); n = len(p); size = (n - FIRST) // RUNS; first = n - size * RUNS
    W = strategies(f); L = np.log1p(np.maximum(daily(W, ret), -0.99)); best, crowd = np.zeros(n), np.zeros(n)
    for a in range(first, n, size):
        past = L[250:a - 1]; steady = past.mean(0) / (past.std(0) + 1e-9)
        best[a:a + size] = W[a:a + size, int(past.sum(0).argmax())]
        crowd[a:a + size] = W[a:a + size][:, np.argsort(-steady)[:W.shape[1] // 20]].mean(1)
    rule = (f.iloc[:, 1] < 0).astype(float).to_numpy()      # level of the first series: crude stocks, or imports
    return {k: daily(w, ret)[first:] for k, w in (("rule", rule), ("best", best), ("crowd", crowd), ("model", model(f, np.log(p))), ("holding", np.ones(n)))}


def study(p: np.ndarray, f: pd.DataFrame, res: dict[str, np.ndarray]) -> dict[str, Any]:
    """What did the best do differently, and did it last? Strategies are ranked on the first half and checked on the second."""
    n = len(p); first = n - len(res["holding"]); mid = first + len(res["holding"]) // 2
    D = daily(strategies(f), np.append(0, p[1:] / p[:-1] - 1)); nm = names(f); hold = res["holding"]
    st = lambda x: x.mean(0) / (x.std(0) + 1e-9) * np.sqrt(252)  # noqa: E731
    a, b = st(D[first:mid]), st(D[mid:]); used = (D[first:mid] != 0).mean(0) > 0.05
    ia = np.where(used)[0]; top = ia[np.argsort(-a[ia])][:max(10, len(ia) // 20)]
    ha, hb = float(st(hold[:mid - first])), float(st(hold[mid - first:]))
    traits = pd.Series([nm[i].rsplit("|", 2)[0] for i in top]).value_counts()
    per = lambda v: np.prod(1 + v.reshape(RUNS, -1), 1) - 1  # noqa: E731
    size = len(hold) // RUNS; win = np.argsort(-per(res["best"])); k = RUNS // 5; g = np.arange(first, n).reshape(RUNS, size); lr = np.diff(np.log(p), prepend=np.log(p[0]))
    trait = {"oil price move in the run": per(hold), "daily swing": lr[g].std(1) * np.sqrt(252), "oil move in the 3 months before": np.array([np.log(p[x[0] - 1] / p[x[0] - 64]) for x in g])}
    trait.update({c + " at the start": np.array([f[c].iloc[x[0] - 1] for x in g], float) for c in f.columns if c.endswith("level")})
    return {"strategies": int(len(ia)), "first_vs_second_half": float(np.corrcoef(pd.Series(a[ia]).rank(), pd.Series(b[ia]).rank())[0, 1]),
            "top_first_half": float(a[top].mean()), "same_ones_second_half": float(b[top].mean()), "all_second_half": float(b[ia].mean()),
            "holding_halves": [ha, hb], "top_beating_holding_later": float((b[top] > hb).mean()), "what_the_top_used": traits.head(6).to_dict(),
            "best_20_runs_vs_other_80": {c: [float(np.nanmean(v[win[:k]])), float(np.nanmean(v[win[k:]]))] for c, v in trait.items()}}


def score(v: np.ndarray) -> dict[str, float]:
    per = np.prod(1 + v.reshape(RUNS, -1), 1) - 1; eq = np.cumprod(1 + v)
    return {"ten_dollars": float(10 * eq[-1]), "a_year": float(eq[-1] ** (252 / len(v)) - 1), "steadiness": float(v.mean() / (v.std() + 1e-12) * np.sqrt(252)),
            "worst_fall": float((1 - eq / np.maximum.accumulate(np.append(1, eq))[1:]).max()), "runs_in_profit": int((per > 0).sum()),
            "runs_20pct": int((per >= 0.2).sum()), "best_run": float(per.max()), "worst_run": float(per.min())}


def load(price_csv: str, weekly_csv: str) -> tuple[pd.DatetimeIndex, np.ndarray, pd.DataFrame]:
    d = pd.read_csv(price_csv, parse_dates=["Date"]); w = pd.read_csv(weekly_csv, parse_dates=["Date"], index_col="Date").sort_index()
    return pd.DatetimeIndex(d["Date"]), d["Price"].where(d["Price"] > 0).ffill().to_numpy(float), w


def _luck(t: tuple[pd.DatetimeIndex, np.ndarray, pd.DataFrame, int]) -> dict[str, float]:
    dates, p, feat, shift = t
    f = pd.DataFrame(np.roll(feat.to_numpy(), shift, axis=0), feat.index, feat.columns)
    return {k: score(v)["steadiness"] for k, v in trade(p, on_days(f, dates)).items()}


def run(price_csv: str, weekly_csv: str, luck: int = LUCK, columns: list[str] | None = None) -> dict[str, Any]:
    dates, p, w = load(price_csv, weekly_csv); w = w[columns] if columns else w; feat = features(w); feat = feat[feat.index >= dates[0] - pd.Timedelta(days=30)]
    res = trade(p, on_days(feat, dates)); out: dict[str, Any] = {"summary": {k: score(v) for k, v in res.items()}}
    first = len(p) - len(res["rule"]); out.update({"from": str(dates[first].date()), "to": str(dates[-1].date()), "days_each": len(res["rule"]) // RUNS, "series": list(w.columns)})
    out["every"] = {k: [round(float(x), 5) for x in np.prod(1 + v.reshape(RUNS, -1), 1) - 1] for k, v in res.items()}
    half = len(res["rule"]) // 2; out["halves"] = {k: [float(10 * np.prod(1 + v[:half])), float(10 * np.prod(1 + v[half:]))] for k, v in res.items()}
    out["study"] = study(p, on_days(feat, dates), res)
    if luck:
        shifts = np.random.default_rng(1).integers(104, len(feat) - 104, luck)
        with ProcessPoolExecutor(os.cpu_count()) as ex:
            ran = list(ex.map(_luck, [(dates, p, feat, int(s)) for s in shifts]))
        out["beats_wrong_years"] = {k: float(np.mean([out["summary"][k]["steadiness"] > r[k] for r in ran])) for k in res if k != "holding"}
    return out


def main() -> None:
    a = argparse.ArgumentParser(); a.add_argument("prices"); a.add_argument("weekly"); a.add_argument("--out"); a = a.parse_args()
    done = {}
    for g, cols in GROUPS.items():
        o = done[g] = run(a.prices, a.weekly, columns=cols)
        print(f"\n== {g}: {RUNS} blind runs of {o['days_each']} days, {o['from']} to {o['to']}")
        print("          profit 20%+  a year  $10 ->  steadiness  worst fall  1st half  2nd half  beats wrong years")
        for k, x in o["summary"].items():
            print(f"{k:9} {x['runs_in_profit']:6} {x['runs_20pct']:4} {x['a_year']:7.1%} {x['ten_dollars']:7.2f} {x['steadiness']:9.2f} {x['worst_fall']:11.0%} {o['halves'][k][0]:9.2f} {o['halves'][k][1]:9.2f}   {o['beats_wrong_years'].get(k, float('nan')):.0%}")
        for k, x in o["study"].items():
            print("  ", k, x if not isinstance(x, dict) else {i: [round(j, 2) for j in y] if isinstance(y, list) else y for i, y in x.items()})
    if a.out:
        Path(a.out).write_text(json.dumps(done))


if __name__ == "__main__":
    main()
