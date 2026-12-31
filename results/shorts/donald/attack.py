"""Trying to break score.py with made-up prices, where the true answer is known.   python results/shorts/donald/attack.py      no market data is read"""
import sys, types, numpy as np, pandas as pd
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); import score
rng = np.random.default_rng(31)
def fund(n, jump=0., p=0., day=.03, drift=0., start="2022-01-03"):
    """daily prices; with chance p a day the fund jumps by `jump`; the everyday drift is set so that the fund is worth nothing to nobody (true mean = drift)"""
    r = rng.normal(0, day, n) + drift + np.where(rng.random(n) < p, jump, 0) - p * jump; c = 100 * np.cumprod(1 + np.maximum(r, -.9)); o = np.r_[100, c[:-1]]
    i = pd.bdate_range(start, periods=n); return pd.DataFrame(dict(open=o, high=np.maximum(o, c), low=np.minimum(o, c), close=c, volume=1e6), index=i)
def passed(g): return "right" in g and g["right"] > .6, g.get("sure_it_earns", 0) >= .995, "good_years" in g and int(g["good_years"][0]) >= 4, g.get("worst_fall", 1) <= .2, g["trades"] >= 50
def quick(P, m):
    x = score.trades(P, m.signal(P), m.HOLD); w = x.groupby(x.back.dt.to_period("Q")).gain.agg(["sum", "size"]).to_numpy(); b = rng.integers(0, len(w), (2000, len(w)))
    y = x.groupby(x.back.dt.year).gain.mean(); return dict(right=(x.gain > 0).mean(), sure_it_earns=(w[b, 0].sum(1) / w[b, 1].sum(1) > 0).mean(), good_years=f"{(y > 0).sum()} of {len(y)}", worst_fall=score.pot(x, P)[1], trades=len(x))
def always(t, hold): m = types.SimpleNamespace(NAME="always", WHY="", HOLD=hold); m.signal = lambda P: pd.DataFrame({t: -1. * (P[t].close > 0)}); return m

print("1. A WORTHLESS SHORT ON FIVE YEARS: how often does it get through? Costs and fee are paid back by the drift, so the true gain is exactly zero.")
print("   fund                                              | right on average | 'sure' >= 99.5 % (should be 0.5 %) | all five marks")
cost = (2 * .0015 + .06 * 5 / 252) / 5
for text, k in (("calm, no jumps", dict(day=.02)), ("jumps 40 % about once a year", dict(day=.02, jump=.4, p=1 / 250)), ("jumps 60 % once in two years", dict(day=.02, jump=.6, p=1 / 500)), ("doubles once in five years", dict(day=.02, jump=1., p=1 / 1250))):
    r = []
    for _ in range(600):
        g = quick({"VIXY": fund(1250, drift=-cost, **k)}, always("VIXY", 5)); a = passed(g); r.append((g["right"], a[1], all(a)))
    r = np.mean(r, 0); print(f"   {text:50}| {r[0]:16.0%} | {r[1]:34.1%} | {r[2]:.1%}")

print("\n2. THE WORST FALL is measured only when trades close. One fund goes against the short for four days and comes back on the fifth.")
P = {"USO": fund(60, day=.0001)}; c = P["USO"].close.to_numpy().copy(); c[21:24] *= 2.5; P["USO"]["close"] = c; P["USO"]["high"] = np.maximum(P["USO"].high, c); x = score.trades(P, always("USO", 5).signal(P), 5)
print(f"   price at 2.5 times for three days, real loss on the way {150 * .1:.0f} % of the pot; score.py says worst fall {score.pot(x, P)[1]:.1%}")

print("\n3. HOW MANY TRADES AT ONCE? 'at most ten at a time' looks only at trades that end on the same day.")
P = {f"T{i}": fund(300) for i in range(40)}; sig = pd.DataFrame({t: np.where(np.arange(300) >= i % 5, -1., 0.) for i, t in enumerate(P)}, index=P["T0"].index); x = score.trades(P, sig, 5)
d = P["T0"].index[150]; print(f"   40 funds in five groups: {((x.sold <= d) & (x.back >= d)).sum()} trades open on one day, share of the pot in trades at most {score.pot(x, P)[2]:.0%}")

print("\n4. DOES THE LOOK-AHEAD CHECK FIND A CHEAT? The rule knows tomorrow's close.")
for share in (.5, .1, .03):
    hit = []
    for _ in range(60):
        P = {"USO": fund(1500)}; q = P["USO"].close.pct_change().quantile(1 - share); m = types.SimpleNamespace(HOLD=1); m.signal = lambda P, q=q: pd.DataFrame({"USO": 1. * (P["USO"].close.pct_change().shift(-1) > q)}); hit.append(score.peeks(P, m) > 0)
    print(f"   cheat that trades on {share:.0%} of the days: found {np.mean(hit):.0%}")

print("\n5. RANDOM DAYS: worthless signs on ten funds that move together. 'beats random days' >= 95 % should come in 5 %.")
r = []
for _ in range(150):
    n = 750; f = rng.normal(0, .03, n); P = {}
    for i in range(10):
        c = 100 * np.cumprod(1 + .95 * f + rng.normal(0, .008, n)); P[f"T{i}"] = pd.DataFrame(dict(open=np.r_[100, c[:-1]], high=c, low=c, close=c, volume=1.), index=pd.bdate_range("2019-01-01", periods=n))
    s = (rng.random(n) < .03) * -1.; m = types.SimpleNamespace(NAME="", HOLD=5); m.signal = lambda P: pd.DataFrame({t: s for t in P}, index=P["T0"].index); r.append(score.grade(P, m, 200).get("beats_random_days", 0) >= .95)
print(f"   it comes in {np.mean(r):.0%}")
