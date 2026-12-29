"""The ship and stock test may use only what was known at the time, and must recognise a signal that really works."""
import numpy as np
import pandas as pd

from tankerwatch.research import history as H


def test_later_data_never_changes_an_earlier_signal():
    rng = np.random.default_rng(1)
    days = pd.Series(1e6 + rng.normal(0, 1e5, 400), pd.date_range("2020-01-01", periods=400))
    weeks = pd.Series(3e5 + np.cumsum(rng.normal(0, 3e3, 600)), pd.date_range("2005-01-07", periods=600, freq="7D"))
    for make, x, late in ((H.ship_signal, days, 10), (H.stock_signal, weeks, 7)):
        y = x.copy(); y.iloc[-20:] *= 3
        known = x.index[-20] + pd.Timedelta(days=late)                # the first day the changed data could be known
        a, b = make(x), make(y)
        assert len(a[a.index < known]) > 50
        pd.testing.assert_series_equal(a[a.index < known], b[b.index < known])
        assert not a[a.index >= known].equals(b[b.index >= known])


def test_a_real_signal_is_found_and_noise_is_not():
    rng = np.random.default_rng(2); n = 1500; idx = pd.bdate_range("2015-01-01", periods=n)
    noise = pd.Series(rng.normal(size=n), idx)
    move = rng.normal(0, 0.01, n); move[2:] += 0.008 * np.sign(noise.to_numpy()[:-2])      # earned two days after it is known
    p = pd.Series(50 * np.exp(np.cumsum(move)), idx)
    assert H.judge(p, noise, 300)["luck"] < 0.017
    assert H.judge(p, pd.Series(rng.normal(size=n), idx), 300)["luck"] > 0.017
    early = noise.shift(-1).dropna()                                   # tomorrow's signal earns nothing through this delay
    assert H.judge(p, early, 300)["ten"] < H.judge(p, noise, 300)["ten"]
