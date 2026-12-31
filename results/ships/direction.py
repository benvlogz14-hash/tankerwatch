"""Told after the exam, decides nothing: how often do the ships point the right way (official number above or below its own 13-week average)?"""
import pandas as pd, numpy as np; from check import year, moored; from berths import load
if __name__ == "__main__":
    e = pd.read_csv("donald/eia.csv", parse_dates=["week"]).set_index("week")
    y = year(e, "tracks_2023.csv.xz+tracks_2024.csv.xz+tracks_2025.csv.xz", "2023-02-03", "2025-12-26", moored(load()))
    for k, q in y.items():
        ok = np.sign(q.ship) == np.sign(q.off); big = q.ship.abs() >= q.ship.abs().median(); print(f"{k:8} right way {ok.mean():.1%} of {len(q)} weeks | by year", {int(a): f"{b:.0%}" for a, b in ok.groupby(q.index.year).mean().items()}, f"| when the ships swing more than usual {ok[big].mean():.1%} of {big.sum()} | always saying the commoner side {max((q.off > 0).mean(), (q.off < 0).mean()):.1%}")
