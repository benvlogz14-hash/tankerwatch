"""The blind test must leak nothing: changing later prices may not change earlier decisions or the training."""
import numpy as np
import pandas as pd

from tankerwatch.research import blind
from tankerwatch.research.sweeps import research_backtest


def _prices(n, seed=1):
    return 60 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.02, n)))


def test_future_prices_do_not_change_the_past(monkeypatch):
    monkeypatch.setattr(blind, "CHOICES", blind.CHOICES[:5])
    n = blind.WARMUP + blind.TRAIN + 60
    a = _prices(n); b = a.copy(); b[-20:] *= 5
    ca, cb = (research_backtest(blind.blind_frame(x), blind.UNTRAINED, 60, 10.0)["equity_curve"] for x in (a, b))
    assert ca[:40] == cb[:40] and ca[40:] != cb[40:]
    ra, rb = blind.one((0, a, 60, 10.0)), blind.one((0, b, 60, 10.0))
    assert ra["learned"] == rb["learned"] and ra["train_return"] == rb["train_return"]
    assert ra["violations"] == 0


def test_real_dates_never_reach_the_bot():
    f = blind.blind_frame(_prices(200))
    assert abs((f.index[-1] - pd.Timestamp.now(tz="UTC")).days) <= 1
    assert blind.blind_frame(np.array([20.0, -37.0, 10.0]))["close"].isna().sum() == 1


def test_memory_only_uses_finished_stretches():
    n = len(blind.CHOICES)
    def stretch(best, train):
        return {"train_scores": [0.1 if i == train else 0.0 for i in range(n)],
                "every": [{"metrics": {"total_return": 0.5 if i == best else 0.0}} for i in range(n)]}
    out = [stretch(3, 1), stretch(5, 2), stretch(6, 2)]
    blind.remember(out)
    assert out[0]["memory_learned"] == blind.CHOICES[1]      # only the first training
    assert out[1]["memory_learned"] == blind.CHOICES[3]      # learned from stretch 1, not from stretch 2 itself
