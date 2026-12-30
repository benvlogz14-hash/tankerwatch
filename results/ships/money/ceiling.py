"""The ceiling: what would it be worth to KNOW the official weekly oil number the evening before it comes out? No ship is used here.
python results/ships/money/ceiling.py        weeks 2017-04 to 2024-12, USO, fake money. Written before it was run.
Surprise = the number minus the average of its last 13 values (for stocks: weekly change). Good for the price: low net imports, falling stocks.
Entry: close of the day before the report. Exit: open or close of report day, or close 1 / 4 days later. Cost 0.10 % per round trip (0.05 % each way).
A guess 'as good as the ships' = right to 0.5 (J3 in 2022, net), 2,000 pretend sets of guesses each. The market's own expectation is not in our data, so the 'surprise' is ours, not Wall Street's."""
import numpy as np, pandas as pd
from pathlib import Path
H = Path(__file__).parent; COST = .001; rng = np.random.default_rng(7)
e = pd.read_csv(H.parent / "donald/eia.csv", parse_dates=["week", "published"]); p = pd.read_csv(H / "uso.csv", index_col=0, parse_dates=True)
s = pd.DataFrame({"net imports": -(e.net - e.net.shift(1).rolling(13).mean()), "stocks": -(e.stocks.diff() - e.stocks.diff().shift(1).rolling(13).mean())}); s = s.assign(day=e.published).dropna()
i = p.index.searchsorted(s.day); ok = (i > 0) & (i + 4 < len(p)) & np.array([a < len(p) and p.index[a] == d for a, d in zip(i, s.day)]); s, i = s[ok], i[ok]; C, O = p.close.to_numpy(), p.open.to_numpy()
R = {"next open": O[i] / C[i - 1] - 1, "report day close": C[i] / C[i - 1] - 1, "1 day later": C[i + 1] / C[i - 1] - 1, "4 days later": C[i + 4] / C[i - 1] - 1}; yr = s.day.dt.year.to_numpy(); print(len(s), "reports,", s.day.min().date(), "to", s.day.max().date())
def line(z, r, m):
    z, r = z[m], r[m]; up = z > 0; b = np.where(up, r, -r) - COST; long = r[up] - COST; big = np.abs(z) > np.quantile(np.abs(z), .67)
    return f"right side {np.mean((r > 0) == up):.0%} | both ways {b.mean()*1e4:+4.0f} a trade (yearly score {b.mean()/b.std()*52**.5:+.2f}) | only buying {long.mean()*1e4:+4.0f} against {r.mean()*1e4-10:+4.0f} for buying every week | the third with the biggest surprise {b[big].mean()*1e4:+4.0f}"
for name in ("net imports", "stocks"):
    z = s[name].to_numpy()
    print(f"\nKNOWING {name.upper()} PERFECTLY (gains in hundredths of a percent, after cost)")
    for ex, r in R.items():
        sg = np.where(z > 0, 1, -1); me = (sg * r).mean(); luck = np.mean([(rng.permutation(sg) * r).mean() < me for _ in range(5000)])
        print(f"  {ex:17} {line(z, r, yr > 0)} | beats {luck:.1%} of dealt copies"); print(f"  {'   without 2020':17} {line(z, r, yr != 2020)}")
    g = (z - z.mean()) / z.std(); print("  A guess right to 0.5 / 0.3, both ways, after cost, 2,000 sets:")
    for ex, r in R.items():
        t = []
        for q in (.5, .3):
            G = q * g + (1 - q * q) ** .5 * rng.normal(size=(2000, len(g))); b = (np.where(G > 0, 1, -1) * r - COST).mean(1) * 1e4; t.append(f"middle {np.median(b):+4.0f}, better than nothing in {np.mean(b > 0):.0%}")
        print(f"    {ex:17} {' / '.join(t)}")
    print("  By year, report day close, both ways:", ", ".join(f"{y} {(np.where(z > 0, 1, -1) * R['report day close'] - COST)[yr == y].mean()*1e4:+.0f}" for y in sorted(set(yr))))
