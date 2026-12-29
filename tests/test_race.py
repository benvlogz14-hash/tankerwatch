"""The Race: wishes are written down once and never change, the sums match the arena, only live prices count, and nothing trades."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from tankerwatch.research.learner import daily
from tankerwatch.trading import race, week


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
    assert out["days"] == 80 and out["stage"] == "done" and not out["health"]["late_days"]
    for pot in out["pots"][:-1]:                  # the curve rule needs futures prices, see below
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


def test_the_verdict_is_written_once_and_kept():
    p = _prices(); j = _run(p, 1020, 1084); assert not race.judge(j, p)                       # 62 days traded: too early
    j = _run(p, 1020, 1085); holed = {f: s.drop(s.index[1050]) for f, s in p.items()}
    assert not race.judge(j, holed) and race.standings(j, holed)["verdict"] is None           # a price is missing: wait
    assert race.judge(j, p); want = json.dumps(j["verdict"]); assert not race.judge(j, p)
    j["verdict"]["calm_down"]["passed"] = True; race.record(j, p, _at(p["USO"].index[1099]))   # later days, a restart, no internet
    assert json.loads(want)["day"] == p["USO"].index[1084].isoformat() and [x.get("passed") for x in race.standings(j)["pots"]][1] is True


def test_a_price_that_comes_in_late_is_added_and_marked():
    p = _prices(); gone = p["BNO"].index[1025]; q = {"USO": p["USO"], "BNO": p["BNO"].drop(gone)}; j = _run(q, 1020, 1025)
    race.record(j, {f: s[s.index <= p["USO"].index[1027]] for f, s in q.items()}, _at(p["USO"].index[1027]))
    assert gone.isoformat() not in j["days"] and race.standings(j, q)["health"]["lost_days"] == [gone.isoformat()] and not race.standings(j, q)["health"]["ok"]
    race.record(j, {f: s.iloc[:1028] for f, s in p.items()}, _at(p["USO"].index[1027]))
    assert j["days"][gone.isoformat()]["late"] and race.standings(j, p)["health"]["lost_days"] == []


def test_late_means_after_the_next_close():
    at = lambda *a: datetime(2026, 1, *a, tzinfo=timezone.utc)
    assert not race.is_late(date(2026, 1, 5), at(6, 1)) and race.is_late(date(2026, 1, 5), at(9, 1))           # Monday
    assert not race.is_late(date(2026, 1, 9), at(12, 15)) and race.is_late(date(2026, 1, 9), at(12, 21))       # Friday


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

    async def no_curves(today): return {f: pd.Series(-.01, s.index) for f, s in p.items()}

    async def broken(today):
        raise RuntimeError("no internet")
    monkeypatch.setattr(race, "_prices", {}); monkeypatch.setattr(race, "fetch", broken); monkeypatch.setattr(race, "fetch_curves", no_curves); day = p["USO"].index[1050]; now = datetime(day.year, day.month, day.day, 15, tzinfo=timezone.utc)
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


def test_an_older_journal_without_the_new_rule_still_works():
    p = _prices(); j = _run(p, 1020, 1030)
    for d in j["days"].values():
        for f in race.FUNDS:
            d[f].pop("new_high")
    race.record(j, {f: s.iloc[:1031] for f, s in p.items()}, _at(p["USO"].index[1030])); out = race.standings(j, p)
    assert out["pots"][3]["id"] == "new_high" and out["pots"][3]["money"] == 1000 and out["days"] == 11


def test_new_high_buys_the_high_and_sells_the_low():
    days = [d.date() for d in pd.bdate_range("2022-01-03", periods=120)]
    p = pd.Series([50.0] * 60 + [51.0 + i for i in range(30)] + [80.0 - 2 * i for i in range(30)], days); w = race.new_high(p)
    assert w.iloc[59] == 0 and w.iloc[60] == 1 and w.iloc[89] == 1 and w.iloc[-1] == 0


def test_futures_months_and_their_last_days():
    assert race.expiry("CL", 2026, 2) == date(2026, 1, 20) and race.expiry("CL", 2024, 5) == date(2024, 4, 22) and race.expiry("BZ", 2026, 3) == date(2026, 1, 30)
    assert [s for s, _ in race.months("CL", date(2026, 12, 29), 2)] == ["CLG27.NYM", "CLH27.NYM"] and [s for s, _ in race.months("BZ", date(2026, 12, 28), 1)] == ["BZH27.NYM"]


def test_the_curve_rule_owns_oil_only_when_next_month_is_cheaper():
    p = _prices(); d = p["USO"].index; j = {}
    for i in range(1020, 1030):
        c = {f: pd.Series({d[i]: -.01 if i < 1025 else .01}) for f in race.FUNDS} if i != 1028 else {}
        race.record(j, {f: s.iloc[:i + 1] for f, s in p.items()}, _at(d[i]) + timedelta(hours=7), c)
    assert [x["USO"]["curve"] for x in j["days"].values()] == [1.0] * 5 + [0.0] * 5
    out = race.standings(j, p); assert out["health"]["no_curve"] == 1 and not out["health"]["ok"] and 0 <= out["pots"][4]["beats_copies"] <= 100
    days = [date(2026, 12, 28)]; closes = {s: pd.Series({days[0]: v}) for (s, _), v in zip(race.months("CL", days[0], 2), (80.0, 79.0))}
    assert race.curve("CL", closes, days).iloc[0] < 0 and race.curve("CL", {}, days).empty


def test_a_missing_futures_price_is_waited_for_and_then_saved_right():
    p = _prices(); d = p["USO"].index; j = {}; q = {f: s.iloc[:1021] for f, s in p.items()}; good = {f: pd.Series({d[1020]: -.01}) for f in race.FUNDS}
    assert race.record(j, q, _at(d[1020]) - timedelta(hours=10), {"USO": good["USO"]}) == 0 and not j.get("days")
    assert race.record(j, q, _at(d[1020]) - timedelta(hours=9), good) == 1 and "no_curve" not in next(iter(j["days"].values()))
    k = {}; assert race.record(k, q, _at(d[1020]) + timedelta(hours=7), {}) == 1 and next(iter(k["days"].values()))["no_curve"] and not next(iter(k["days"].values()))["late"]


def test_the_race_can_run_for_years():
    p = _prices(2400); j = {"start": p["USO"].index[1000].isoformat(), "days": {}}
    race.record(j, p, _at(p["USO"].index[-1]), {f: pd.Series(-.01, p["USO"].index) for f in race.FUNDS})
    out = race.standings(j, p); assert out["days"] == 1400 and all(0 <= x["beats_copies"] <= 100 for x in out["pots"][1:])


def test_the_week_call_never_looks_ahead_and_steps_out_for_five_days():
    p = _prices()["USO"]; s = week.score(p)
    assert np.allclose(week.score(p.iloc[:900]), s.iloc[:900]) and len(week.rules()["up"]) == len(week.rules()["down"]) == 200
    d, w = week.drop(p).to_numpy(), week.week_call(p).to_numpy(); assert 0 < d.sum() < len(d)
    assert all(abs(w[i] - (1 - d[i - 4:i + 1].mean())) < 1e-9 for i in range(4, len(d)))


def test_the_week_call_is_written_down_and_scored():
    p = _prices(); idx = p["USO"].index; j = _run(p, 1020, 1060); v = race.week_view(j, p); d = {f: week.drop(p[f]) for f in race.FUNDS}
    assert v["day"] == idx[1059].isoformat() and v["drop"] == {f: bool(d[f].iloc[1059]) for f in race.FUNDS}
    calls = [(f, i) for f in race.FUNDS for i in range(1020, 1060) if d[f].iloc[i]]
    assert v["moments"] == 80 and v["calls_checked"] == len(calls) and v["calls_right"] == sum(p[f].iloc[i + 6] < p[f].iloc[i + 1] for f, i in calls)
    early = race.week_view({"start": j["start"], "days": {k: x for k, x in list(j["days"].items())[:6]}}, {f: s.iloc[:1026] for f, s in p.items()})
    assert early["moments"] == 0 and race.week_view({}, p) is None
