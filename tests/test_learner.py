"""The learners may use only the past: changing later prices must not change any earlier choice or result."""
import numpy as np
import pandas as pd

from tankerwatch.research import learner as L


def test_nothing_leaks_from_the_future(tmp_path):
    n = L.FIRST + 10 * 40
    p = 60 * np.exp(np.cumsum(np.random.default_rng(3).normal(0, 0.02, n)))
    q = p.copy(); q[-40:] *= np.linspace(1, 3, 40)          # only the last run differs
    out = []
    for name, x in (("a", p), ("b", q)):
        f = tmp_path / f"{name}.csv"; pd.DataFrame({"Date": pd.bdate_range("2001-01-01", periods=n).strftime("%Y-%m-%d"), "Price": x}).to_csv(f, index=False)
        out.append(L.run(str(f), 10))
    for k in ("best", "crowd", "model", "holding"):
        assert out[0]["every"][k][:9] == out[1]["every"][k][:9], k
        assert min(out[0]["every"][k]) > -1
    assert out[0]["picked"] == out[1]["picked"]              # the last pick was made before the last run began


def test_never_short_and_never_borrowed():
    p = 60 * np.exp(np.cumsum(np.random.default_rng(4).normal(0, 0.03, 900)))
    w, names = L.strategies(p)
    assert w.min() >= 0 and w.max() <= 1 + 1e-9 and w.shape[1] == len(names) > 3000
