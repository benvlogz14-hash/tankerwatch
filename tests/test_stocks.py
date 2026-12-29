"""Oil stocks test: no number may be used before it was published, and later data may not change earlier results."""
import numpy as np
import pandas as pd

from tankerwatch.research import stocks as S


def _data(tmp_path, tag, bump_after=None):
    days = pd.bdate_range("1986-01-02", periods=S.FIRST + 1000); weeks = pd.date_range("1982-01-01", days[-1], freq="W-FRI")
    p = 40 * np.exp(np.cumsum(np.random.default_rng(1).normal(0, 0.02, len(days)))); s = 3e5 * np.exp(np.cumsum(np.random.default_rng(2).normal(0, 0.01, len(weeks))))
    if bump_after is not None:
        p = np.where(days > bump_after, p * 1.7, p); s = np.where(weeks > bump_after, s * 0.6, s)
    a, b = tmp_path / f"{tag}p.csv", tmp_path / f"{tag}w.csv"
    pd.DataFrame({"Date": days, "Price": p}).to_csv(a, index=False); pd.DataFrame({"Date": weeks, "crude": s}).to_csv(b, index=False)
    return str(a), str(b), days


def test_later_data_never_changes_earlier_results(tmp_path):
    a = _data(tmp_path, "a"); cut = a[2][-300]; b = _data(tmp_path, "b", cut)
    x, y = S.run(*a[:2], luck=0), S.run(*b[:2], luck=0)
    for k in x["every"]:
        assert x["every"][k][:69] == y["every"][k][:69], k          # 10 days a run: these end before the change
    assert x["every"]["best"] != y["every"]["best"]


def test_a_number_is_not_known_before_it_is_published():
    f = pd.DataFrame({"x": [1.0, 2.0]}, index=pd.to_datetime(["2024-01-05", "2024-01-12"]))     # Fridays
    d = S.on_days(f, pd.bdate_range("2024-01-08", "2024-01-19"))["x"]
    assert d[:"2024-01-10"].isna().all() and d["2024-01-11"] == 1.0 and d["2024-01-17"] == 1.0 and d["2024-01-18"] == 2.0
