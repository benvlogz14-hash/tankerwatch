"""The live record's four-way mix: never more than it has, one day late, evened out monthly."""
import importlib.util
import re
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SRC = Path(__file__).resolve().parents[1] / "results/live/ledger.py"


@pytest.fixture
def led(tmp_path):
    f = tmp_path / "ledger_copy.py"
    f.write_text(re.sub(r"\nasyncio\.run\(main\(\)\)\s*$", "\n", SRC.read_text()).replace("H.parents[1]", f"{str(SRC.parents[2])!r}"))
    spec = importlib.util.spec_from_file_location("ledger_copy", f); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


def _p(n=200):
    d = [x.date() for x in pd.bdate_range("2026-01-01", periods=n)]; g = np.random.default_rng(3)
    return pd.DataFrame({k: 50 * np.exp(np.cumsum(g.normal(0, .02, n))) for k in ("oil", "stocks", "bonds", "gold")}, d)


def test_old_days_never_change_and_the_wish_uses_only_the_past(led):
    p = _p(); j = {}; now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    led.mix_record(j, p.iloc[:150], now); a = dict(j["mix"]); led.mix_record(j, p, now)
    assert len(a) == 1 and len(j["mix"]) == 51 and all(j["mix"][k] == v for k, v in a.items())
    assert [x["oil_wish"] for x in j["mix"].values()] == list((p.oil > p.oil.rolling(100).mean()).iloc[149:])


def test_money_adds_up_and_is_never_borrowed(led):
    p = _p(); j = {}; now = datetime(2026, 12, 1, tzinfo=timezone.utc); led.mix_record(j, p.iloc[:120], now); led.mix_record(j, p, now); line, _ = led.mix_money(j, p)
    assert len(line) == 81 and line[0] == 1000 and 997 < line[1] < 1000 and min(line) > 0
    flat = p * 0 + 50.0; k = {}; led.mix_record(k, flat.iloc[:120], now); led.mix_record(k, flat, now); out, oil = led.mix_money(k, flat)
    assert not oil and abs(out[-1] - (1000 - 750 * .0015)) < .1 and max(out) <= 1000
