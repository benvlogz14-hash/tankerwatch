"""The breeding machine must not look ahead: changing later prices may not change earlier years."""
import numpy as np
import pandas as pd

from tankerwatch.research import evolve as E


def test_later_prices_never_change_earlier_years(monkeypatch):
    monkeypatch.setattr(E, "POP", 24); monkeypatch.setattr(E, "GENS", 2); monkeypatch.setattr(E, "TOP", 5)
    days = pd.bdate_range("1990-01-01", "1999-12-31"); rng = np.random.default_rng(3)
    d = pd.DataFrame({"price": 100 * np.exp(np.cumsum(rng.normal(0, .02, len(days)))), "gap": rng.normal(0, .01, len(days)), "x:month": rng.normal(0, 1, len(days))}, days)
    b = d.copy(); late = b.index >= "1998-01-01"; b.loc[late, "price"] *= np.linspace(1, 3, late.sum()); b.loc[late, "gap"] *= -1
    x, y = (E.breed({"crude": z}, 1)[0]["crude"] for z in (d, b))
    assert np.allclose(x[:"1997"], y[:"1997"]) and not np.allclose(x["1998":], y["1998":])
