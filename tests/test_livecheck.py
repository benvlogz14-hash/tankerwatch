"""Offline tests for tools/livecheck.py: fake connectors only, no network, no real keys."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

_TMP = tempfile.mkdtemp(prefix="tw-livecheck-test-")
os.environ.setdefault("TW_APP__DATA_DIR", _TMP)
os.environ.setdefault("TW_CONFIG", str(Path(_TMP) / "no-such-config.yaml"))

import pytest  # noqa: E402

_spec = importlib.util.spec_from_file_location("livecheck", Path(__file__).parents[1] / "tools" / "livecheck.py")
lc = importlib.util.module_from_spec(_spec)
sys.modules["livecheck"] = lc
_spec.loader.exec_module(lc)

KEY = "Zq9/xW+7vKt3=Lm5"
AIS_OK = "ok: 50 messages in 5s (40 positions, 10 statics, 3 tanker fixes)"


class Fake:
    def __init__(self, result=(True, "fine"), key=None, on=True, cost=0.0, names=()):
        self.result, self.key, self.on, self.monthly_cost_usd, self.key_names = result, key, on, cost, names
        self.requires_key = bool(names)

    def enabled(self):
        return self.on

    def key_present(self):
        return not self.requires_key or bool(self.key)

    async def test(self):
        if self.result == "hang":
            while True:                 # ignores cancellation, like a stuck library
                try:
                    await asyncio.sleep(0.5)
                    return True, "late"
                except asyncio.CancelledError:
                    pass
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def config(**keys):
    return SimpleNamespace(data={"keys": keys}, has_key=lambda *n: all(keys.get(k) for k in n))


def fakes(**over):
    base = {"aisstream": Fake((True, AIS_OK), KEY, names=("aisstream",)), "prices": Fake((True, "USO 70.10")),
            "flights": Fake(), "weather": Fake(), "aishub": Fake(on=False, names=("aishub_username",)),
            "datalastic": Fake(cost=49.0, names=("datalastic",))}
    return {**base, **over}


def check(conns, timeout=0.2, **keys):
    return {r.name: r for r in asyncio.run(lc.run_checks(conns, config(**keys), timeout=timeout))}


def test_all_essential_ok(capsys):
    res = check(fakes(), aisstream=KEY)
    assert {n: r.status for n, r in res.items()} == {
        "aisstream": "OK", "prices": "OK", "eia": "NO KEY", "alphavantage": "NO KEY", "flights": "OK",
        "opensky": "NO KEY", "weather": "OK", "aishub": "SKIPPED", "datalastic": "SKIPPED"}
    assert lc.report(list(res.values()), False) == 0
    out = capsys.readouterr().out
    assert out.isascii() and out.strip().splitlines()[-1].startswith("READY")
    assert len(out.strip().splitlines()) == len(lc.FEEDS) + 2


def test_optional_failure_does_not_block():
    res = check(fakes(weather=Fake((False, "ConnectError: no route"))))
    assert res["weather"].status == "FAILED" and "internet" in res["weather"].next_step
    assert lc.verdict(list(res.values()))[0]


@pytest.mark.parametrize("over,status", [
    ({"prices": Fake((False, "no data returned for USO"))}, "FAILED"),
    ({"prices": Fake(RuntimeError("boom"))}, "FAILED"),
    ({"prices": Fake(on=False)}, "FAILED"),
    ({"prices": None}, "FAILED"),
    ({"aisstream": Fake(names=("aisstream",))}, "NO KEY"),
    ({"aisstream": Fake((True, "ok: 9 messages in 5s (0 positions, 9 statics, 0 tanker fixes)"), KEY, names=("aisstream",))},
     "FAILED"),
])
def test_essential_problem_blocks(over, status, capsys):
    res = check(fakes(**over))
    assert res[next(iter(over))].status == status
    assert lc.report(list(res.values()), True) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ready"] is False and data["verdict"].startswith("NOT READY") and len(data["feeds"]) == len(lc.FEEDS)


def test_hang_is_cut_off_and_checks_run_together():
    async def timed():
        t = time.monotonic()
        out = await lc.run_checks(fakes(prices=Fake("hang"), weather=Fake("hang")), config(), timeout=0.2)
        return time.monotonic() - t, {r.name: r for r in out}
    took, res = asyncio.run(timed())
    assert took < 0.38
    assert res["prices"].status == res["weather"].status == "FAILED" and "timed out" in res["prices"].detail


def no_part_of(key, text):
    return not any(key[i:i + 4].lower() in text.lower() for i in range(len(key) - 3))


@pytest.mark.parametrize("msg", [
    f"bad key {KEY}", f"cut short {KEY[:9]}", f"ends in ****{KEY[-4:]}", f"key={lc.quote(KEY, safe='')} refused",
    f"403 Forbidden for url 'https://user:{KEY}@x.test/a?api-key={KEY}&b=1' caf\u00e9", f"upper {KEY.upper()}\nline two",
])
def test_key_never_printed(msg, capsys):
    res = check(fakes(aisstream=Fake(RuntimeError(msg), KEY, names=("aisstream",))), aisstream=KEY)
    for as_json in (False, True):
        lc.report(list(res.values()), as_json)
        out = capsys.readouterr().out
        assert no_part_of(KEY, out) and out.isascii()


def test_optional_keys_are_really_tried(monkeypatch):
    async def refused(_):
        raise RuntimeError(f"401 Unauthorized {KEY}")
    monkeypatch.setitem(lc.EXTRAS, "eia", ("prices", ("eia",), refused))
    r = check(fakes(), eia=KEY)["eia"]
    assert r.status == "FAILED" and no_part_of(KEY, r.detail) and "key was copied" in r.next_step


def test_real_extra_checks_use_connector_methods():
    from tankerwatch.ingest.prices import ALPHAVANTAGE_FUNCTIONS, PricesConnector
    conn, calls = PricesConnector(), []

    async def fake_json(client, url, *, params=None, headers=None, meter=None):
        calls.append(params["function"])
        return {"data": [{"date": "2026-12-24", "value": "70.1"}]}
    conn._get_json, conn.alphavantage_key = fake_json, lambda: "k"
    assert asyncio.run(lc.check_alphavantage(conn)) == (True, "1 data points")
    assert calls == list(ALPHAVANTAGE_FUNCTIONS)[:1]


def test_broken_config_is_explained_without_quoting_it(monkeypatch, capsys):
    def broken():
        raise ValueError(f"bad yaml near {KEY}")
    monkeypatch.setattr(lc, "load", broken)
    before = os.environ.get("TW_APP__DATA_DIR")
    assert lc.main([]) == 2
    out = capsys.readouterr().out
    assert "config.yaml could not be read" in out and no_part_of(KEY, out)
    assert os.environ.get("TW_APP__DATA_DIR") == before
