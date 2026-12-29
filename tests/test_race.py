"""The Race: wishes are written down once and never change, the sums match the arena, only live prices count, and nothing trades."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from tankerwatch.research.learner import daily
from tankerwatch.trading import race


def _prices(n=1100, seed=1):
    days = [d.date() for d in pd.bdate_range("2022-01-03", periods=n)]
    return {f: pd.Series(70 * np.exp(np.cumsum(np.random.default_rng(seed + i).normal(0, .02, n))), days) for i, f in enumerate(race.FUNDS)}


def _at(d):
    return datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc) + timedelta(days=1)


def _run(p, first, last):
    j = {}
    for i in range(first, last):
        race.record(j, {f: s.iloc[:i + 1] for f, s in p.items()}, _at(p["USO"].index[i]))
    return json.loads(json.dumps(j))


def test_day_by_day_equals_the_arena():
    p = _prices(); j = _run(p, 1020, 1100); out = race.standings(j, p)
    assert out["days"] == 80 and out["stage"] == "done" and out["health"]["ok"]
    for pot in out["pots"]:
        want = np.zeros(80)
        for s in p.values():
            w = race.RULES[pot["id"]][2](s).round(4).to_numpy()[1020:]; r = s.pct_change().to_numpy()[1020:].copy(); r[0] = 0; want += daily(w, r) / 2
        assert pot["money"] == pytest.approx(1000 * np.prod(1 + want), abs=.02)
        assert pot["id"] == "hold" or 0 <= pot["beats_copies"] <= 100


def test_written_days_never_change_and_gaps_are_marked_late():
    p = _prices(); j = _run(p, 1020, 1030); before = json.dumps(j["days"], sort_keys=True)
    q = {f: s * 3 for f, s in p.items()}
    assert race.record(j, {f: s.iloc[:1030] for f, s in q.items()}, _at(p["USO"].index[1029])) == 0 and json.dumps(j["days"], sort_keys=True) == before
    race.record(j, {f: s.iloc[:1033] for f, s in p.items()}, _at(p["USO"].index[1032])); assert [d["late"] for d in j["days"].values()][-3:] == [True, True, False]
    assert race.standings(j, p)["health"]["late_days"] == 2


def test_the_verdict_is_the_one_of_day_63():
    p = _prices(); at63 = race.standings(_run(p, 1020, 1085), p); later = race.standings(_run(p, 1020, 1100), p)
    assert at63["days_traded"] == 63 and [x.get("passed") for x in at63["pots"]] == [x.get("passed") for x in later["pots"]]


def test_a_share_split_does_not_move_the_pots():
    p = _prices(); j = _run(p, 1020, 1060); a = race.standings(j, p); b = race.standings(j, {f: s * 8 for f, s in p.items()})
    assert [x["money"] for x in a["pots"]] == [x["money"] for x in b["pots"]]


def test_step_uses_finished_days_only_and_survives_no_internet(monkeypatch):
    p = _prices(); kv = {}

    class Db:
        async def get_kv(self, k, default=None): return kv.get(k, default)
        async def set_kv(self, k, v): kv[k] = v
    seen = []

    async def fetch(today):
        seen.append(today); return {f: s[[d < today for d in s.index]] for f, s in p.items()}

    async def broken(today):
        raise RuntimeError("no internet")
    monkeypatch.setattr(race, "_prices", {}); monkeypatch.setattr(race, "fetch", broken); day = p["USO"].index[1050]; now = datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc)
    assert asyncio.run(race.step(Db(), now)) == 0 and "no internet" in asyncio.run(race.status(Db(), True))["error"] and not kv
    monkeypatch.setattr(race, "fetch", fetch); assert asyncio.run(race.step(Db(), now)) == 1
    assert max(json.loads(kv[race.KEY])["days"]) < day.isoformat() and asyncio.run(race.step(Db(), now)) == 0
    assert asyncio.run(race.status(Db(), False))["stage"] == "off"


def test_too_little_history_is_refused():
    with pytest.raises(ValueError):
        race.record({}, _prices(200), datetime.now(timezone.utc))


def test_the_race_cannot_trade():
    src = open(race.__file__).read()
    assert "broker" not in src and "submit" not in src and "order(" not in src
