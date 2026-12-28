"""Tests for "Trade it with my own broker": tankerwatch.trading.handoff, GET /api/trading/handoff and
GET /api/trading/route, and the ``trading.my_broker_app`` config value.

The hand-off never sends an order anywhere: it only builds plain words and a link to the broker's own page
for a whitelisted symbol (USO / BNO, R1/R2).
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="tw-handoff-"))
os.environ.setdefault("TW_APP__DATA_DIR", str(_TMP / "data"))
os.environ.setdefault("TW_CONFIG", str(_TMP / "config.yaml"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from tankerwatch import api as api_mod  # noqa: E402
from tankerwatch.config import DEFAULTS, TRADABLE_ALLOWED, settings, validate_shape  # noqa: E402
from tankerwatch.models import Fill, Order, PricePoint, utcnow  # noqa: E402
from tankerwatch.trading.handoff import BROKER_APPS, FOOTER, MY_BROKER_CHOICES, broker_url, build_handoff  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
WEB_INDEX = ROOT / "web" / "index.html"


# ----------------------------------------------------------------------------------------------- unit
def test_broker_apps_shape():
    assert list(BROKER_APPS) == ["alpaca", "robinhood", "webull", "schwab", "fidelity", "etrade", "ibkr"]
    for app_id, app in BROKER_APPS.items():
        assert app["url"].startswith("https://"), app_id
        assert "type the amount" in app["note"].lower(), app_id
        assert "{" not in broker_url(app_id, "USO")
    assert "Paper" in BROKER_APPS["alpaca"]["note"]
    assert "Client Portal" in BROKER_APPS["ibkr"]["note"]
    assert MY_BROKER_CHOICES[0] == "none" and set(MY_BROKER_CHOICES[1:]) == set(BROKER_APPS)


def test_url_templates_use_whitelisted_symbol_only():
    assert broker_url("alpaca", "uso") == "https://app.alpaca.markets/trade/USO"
    assert broker_url("webull", "BNO") == "https://www.webull.com/quote/nysearca-bno"
    assert broker_url("schwab", "USO").endswith("Symbol=USO")
    with pytest.raises(ValueError):
        broker_url("alpaca", "XOM")
    with pytest.raises(ValueError):
        broker_url("alpaca", "USO/../evil")
    with pytest.raises(ValueError):
        broker_url("nope", "USO")


def test_build_handoff_whitelist_and_sides():
    for bad_symbol in ("CL=F", "UCO", "SCO", "XOM", "", None):
        with pytest.raises(ValueError):
            build_handoff(bad_symbol, "buy", 1)
    for bad_side in ("short", "sell_short", "hold", "", None):
        with pytest.raises(ValueError):
            build_handoff("USO", bad_side, 1)
    for bad_qty in (0, -1, 1.5, "x", None):
        with pytest.raises(ValueError):
            build_handoff("USO", "buy", bad_qty)
    out = build_handoff("bno", "SELL", 3.0, 30.0)
    assert out["symbol"] == "BNO" and out["side"] == "sell" and out["qty"] == 3 and out["notional"] == 90.0
    assert out["text"].startswith("SELL 3 BNO at market, about $90")
    assert set(TRADABLE_ALLOWED) == {"USO", "BNO"}


def test_build_handoff_text_links_and_warnings():
    out = build_handoff("USO", "buy", 1100, 88.64, my_broker="schwab", source={"kind": "typed"})
    assert out["text"] == "BUY 1,100 USO at market, about $97,504 at the last price"
    assert out["price"] == 88.64 and out["notional"] == 97504.0
    assert out["links"][0]["id"] == "schwab" and out["links"][0]["mine"] is True
    assert [l["id"] for l in out["links"][1:]] == ["alpaca", "robinhood", "webull", "fidelity", "etrade", "ibkr"]
    assert all(l["url"].startswith("https://") and "mine" not in l for l in out["links"][1:])
    assert all({"id", "name", "url", "note"} <= set(l) for l in out["links"])
    assert out["source"] == {"kind": "typed"}
    assert "This is your own idea, not the bot's: no briefing sits behind it." in out["warnings"]
    assert FOOTER in out["warnings"]
    # no key material anywhere in the payload
    assert "APCA" not in repr(out) and "secret" not in repr(out).lower()


def test_build_handoff_from_order_source_and_missing_price():
    out = build_handoff("USO", "buy", 5, None, my_broker="none",
                        source={"order_id": "o1", "account": "bot", "has_briefing": True})
    assert out["notional"] is None and out["price"] is None
    assert "no recent price" in out["text"]
    assert "mine" not in out["links"][0] and out["links"][0]["id"] == "alpaca"
    assert not any("own idea" in w for w in out["warnings"])
    assert out["source"]["order_id"] == "o1"
    out2 = build_handoff("USO", "buy", 5, 80.0, my_broker="bogus",
                         source={"order_id": "o2", "account": "donald", "has_briefing": False})
    assert any("No briefing was stored" in w for w in out2["warnings"])
    assert not any(l.get("mine") for l in out2["links"])


# --------------------------------------------------------------------------------------------- config
def test_config_default_and_validation():
    assert DEFAULTS["trading"]["my_broker_app"] == "none"
    validate_shape({"trading": {"my_broker_app": "robinhood"}})
    validate_shape({"trading": {"my_broker_app": "none"}})
    with pytest.raises(ValueError, match="my_broker_app"):
        validate_shape({"trading": {"my_broker_app": "coinbase"}})
    with pytest.raises(ValueError, match="my_broker_app"):
        validate_shape({"trading": {"my_broker_app": 3}})


# ------------------------------------------------------------------------------------------------ API
@pytest.fixture(scope="module", autouse=True)
def placeholder_index():
    created = False
    if not WEB_INDEX.exists():
        WEB_INDEX.parent.mkdir(parents=True, exist_ok=True)
        WEB_INDEX.write_text("<!doctype html><!-- tw-test-placeholder --><title>TankerWatch</title>")
        created = True
    yield
    if created and WEB_INDEX.exists() and "tw-test-placeholder" in WEB_INDEX.read_text():
        WEB_INDEX.unlink()


@pytest.fixture(scope="module")
def client():
    import copy
    import tankerwatch.db as dbmod
    _snap = copy.deepcopy(settings.data)
    settings.data.setdefault("app", {})["no_scheduler"] = "1"
    settings.data["app"]["data_dir"] = str(_TMP / "data")
    settings.data["data_mode"] = "simulation"
    settings.data["trading"].update({"broker": "paper", "live_enabled": False, "live_ack": "", "alpaca_paper": True,
                                     "my_broker_app": "none"})
    settings.data.setdefault("keys", {}).update({"alpaca_key": "", "alpaca_secret": ""})
    dbmod._db = None
    app = api_mod.create_app()
    with TestClient(app) as c:
        yield c
    dbmod._db = None
    settings.data.clear()
    settings.data.update(_snap)


def _seed_order(client, oid: str, symbol: str, side: str, qty: float, price: float | None, account="donald",
                briefing: str | None = '{"ready": true}') -> None:
    db = client.app.state.db
    o = Order(id=oid, ts=utcnow(), symbol=symbol, side=side, qty=qty, status="filled" if price else "submitted",
              account=account, briefing_json=briefing)
    client.portal.call(db.upsert_order, o)
    if price is not None:
        client.portal.call(db.add_fill, Fill(order_id=oid, ts=utcnow(), symbol=symbol, side=side, qty=qty,
                                             price=price, account=account))


@pytest.fixture
def live(client, monkeypatch):
    """Live mode with a data check that is ready; the test may change ``brief``."""
    from tankerwatch.trading import bot as bot_mod
    brief = {"ready": True, "simulated": False, "blockers": []}

    async def fake(db, symbol):
        return dict(brief)
    monkeypatch.setattr(bot_mod, "build_briefing", fake)
    monkeypatch.setitem(settings.data, "data_mode", "live")
    return brief


def _ask(client, **params):
    r = client.get("/api/trading/handoff", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_made_up_trades_never_get_a_broker_link(client):
    _seed_order(client, "sim-1", "USO", "buy", 10, 80.0)
    for mode in ("simulation", "hybrid"):
        settings.data["data_mode"] = mode
        try:
            for q in ({"order_id": "sim-1"}, {"symbol": "USO", "side": "buy", "qty": 1}, {"symbol": "USO", "side": "sell", "qty": 1}):
                body = _ask(client, **q)
                assert body["links"] == [] == body["warnings"] and "made-up" in body["blocked"], (mode, q)
        finally:
            settings.data["data_mode"] = "simulation"


def test_live_trades_that_must_not_be_copied(client, live):
    _seed_order(client, "lv-sim", "USO", "buy", 10, 80.0, briefing='{"ready": true, "simulated": true}')
    assert "made-up" in _ask(client, order_id="lv-sim")["blocked"]
    _seed_order(client, "lv-open", "USO", "buy", 10, None)
    assert "never went through" in _ask(client, order_id="lv-open")["blocked"]
    _seed_order(client, "lv-replay", "USO", "buy", 10, 80.0)
    client.portal.call(client.app.state.db.conn.execute, "UPDATE orders SET replay_id='r1' WHERE id='lv-replay'")
    client.portal.call(client.app.state.db.conn.commit)
    assert "replay" in _ask(client, order_id="lv-replay")["blocked"]
    live.update(ready=False, blockers=["WTI price is too old"])
    body = _ask(client, symbol="USO", side="buy", qty=5)
    assert body["links"] == [] and "WTI price is too old" in body["blocked"]
    body = _ask(client, symbol="USO", side="sell", qty=5)            # getting out never waits for the data
    assert body["links"] and body["blocked"] is None and not any("margin" in w for w in body["warnings"])


def test_live_buy_says_cash_only_and_practice_not_finished(client, live):
    _seed_order(client, "lv-old", "USO", "buy", 10, 80.0)
    client.portal.call(client.app.state.db.conn.execute, "UPDATE orders SET ts='2026-01-01T00:00:00+00:00' WHERE id='lv-old'")
    client.portal.call(client.app.state.db.conn.commit)
    words = " ".join(_ask(client, order_id="lv-old")["warnings"])
    assert "Never borrow" in words and "practice run is not finished" in words and "days old" in words


def test_handoff_from_order(client, live):
    _seed_order(client, "ho-1", "USO", "buy", 10, 80.0)
    r = client.get("/api/trading/handoff", params={"order_id": "ho-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["symbol"] == "USO" and body["side"] == "buy" and body["qty"] == 10
    assert body["price"] == 80.0 and body["notional"] == 800.0
    assert body["text"] == "BUY 10 USO at market, about $800 at the last price"
    assert body["source"] == {"order_id": "ho-1", "account": "donald", "has_briefing": True}
    assert [l["id"] for l in body["links"]] == list(BROKER_APPS)
    assert all(l["url"].startswith("https://") for l in body["links"])
    assert FOOTER in body["warnings"]
    assert not any("own idea" in w for w in body["warnings"])


def test_handoff_from_order_without_fill_uses_last_mark(client):
    client.portal.call(client.app.state.db.add_prices,
                       [PricePoint(symbol="BNO", ts=utcnow(), close=31.0, source="test")])
    _seed_order(client, "ho-2", "BNO", "sell", 4, None, account="bot", briefing=None)
    r = client.get("/api/trading/handoff", params={"order_id": "ho-2"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["side"] == "sell" and body["qty"] == 4 and body["price"] == 31.0 and body["notional"] == 124.0
    assert body["source"]["has_briefing"] is False and body["source"]["account"] == "bot"


def test_handoff_order_errors(client):
    assert client.get("/api/trading/handoff", params={"order_id": "nope"}).status_code == 404
    # a stored futures row (legacy) or a short side can never be handed to a broker
    _seed_order(client, "ho-3", "CL=F", "buy", 1, 70.0)
    r = client.get("/api/trading/handoff", params={"order_id": "ho-3"})
    assert r.status_code == 422 and "R1/R2" in r.text
    client.portal.call(client.app.state.db.conn.execute,
                       "INSERT INTO orders (id, ts, symbol, side, qty, type, status, broker, note, account) "
                       "VALUES ('ho-4', '2026-01-01T00:00:00+00:00', 'USO', 'sell_short', 1, 'market', 'new', 'paper', '', 'bot')")
    client.portal.call(client.app.state.db.conn.commit)
    r = client.get("/api/trading/handoff", params={"order_id": "ho-4"})
    assert r.status_code == 422 and "short" in r.text.lower()
    assert client.get("/api/trading/handoff").status_code == 422


def test_handoff_typed(client, live):
    settings.data["trading"]["my_broker_app"] = "fidelity"
    try:
        r = client.get("/api/trading/handoff", params={"symbol": "uso", "side": "buy", "qty": 10})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["symbol"] == "USO" and body["qty"] == 10 and body["source"] == {"kind": "typed"}
        assert body["links"][0]["id"] == "fidelity" and body["links"][0]["mine"] is True
        assert "This is your own idea, not the bot's: no briefing sits behind it." in body["warnings"]
        for params in ({"symbol": "XOM", "side": "buy", "qty": 1}, {"symbol": "USO", "side": "short", "qty": 1},
                       {"symbol": "USO", "side": "sell_short", "qty": 1}, {"symbol": "USO", "side": "buy", "qty": 0},
                       {"symbol": "USO", "side": "buy", "qty": 1.5}, {"symbol": "CL=F", "side": "buy", "qty": 1}):
            assert client.get("/api/trading/handoff", params=params).status_code == 422, params
    finally:
        settings.data["trading"]["my_broker_app"] = "none"


def test_route_paper_book(client):
    r = client.get("/api/trading/route")
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"broker", "mode", "label", "keys_present", "live_enabled", "live_ack_ok", "practice_verdict",
                         "real_money_possible", "next_step", "my_broker_app"}
    assert body["broker"] == "paper" and body["mode"] == "paper_book"
    assert body["label"] == "Practice money in TankerWatch's own book"
    assert body["keys_present"] is False and body["live_enabled"] is False and body["live_ack_ok"] is False
    assert body["real_money_possible"] is False and body["my_broker_app"] == "none"
    assert "Connectors" in body["next_step"]
    assert body["practice_verdict"] in ("health-check", "running", "eligible", "unavailable", None)


def test_route_alpaca_modes_never_leak_keys(client):
    t = settings.data["trading"]
    k = settings.data["keys"]
    saved = dict(t), dict(k)
    try:
        k.update({"alpaca_key": "PKTESTKEY123456", "alpaca_secret": "SECRETVALUE7890"})
        t.update({"broker": "alpaca", "alpaca_paper": True})
        body = client.get("/api/trading/route").json()
        assert body["mode"] == "alpaca_paper" and body["keys_present"] is True and body["real_money_possible"] is False
        assert "PKTESTKEY" not in body.__repr__() and "SECRETVALUE" not in body.__repr__()
        t.update({"alpaca_paper": False, "live_enabled": True, "live_ack": "I UNDERSTAND"})
        body = client.get("/api/trading/route").json()
        assert body["mode"] == "alpaca_live" and body["live_enabled"] is True and body["live_ack_ok"] is True
        # the practice run has not said 'eligible' on an empty database: real money stays impossible (R7)
        assert body["real_money_possible"] is False and "R7" in body["next_step"]
        t.update({"alpaca_paper": False, "live_enabled": True, "live_ack": "i understand"})
        body = client.get("/api/trading/route").json()
        assert body["mode"] == "alpaca_paper" and body["live_ack_ok"] is False
        t.update({"broker": "ibkr", "live_enabled": False, "live_ack": ""})
        body = client.get("/api/trading/route").json()
        assert body["mode"] == "ibkr_paper" and body["broker"] == "ibkr"
    finally:
        t.clear(); t.update(saved[0]); k.clear(); k.update(saved[1])


def test_config_put_my_broker_app(client, live, monkeypatch):
    r = client.put("/api/config", json={"trading": {"my_broker_app": "coinbase"}})
    assert r.status_code == 422, r.text
    r = client.put("/api/config", json={"trading": {"my_broker_app": "robinhood"}})
    assert r.status_code == 200, r.text
    assert client.get("/api/trading/route").json()["my_broker_app"] == "robinhood"
    monkeypatch.setitem(settings.data, "data_mode", "live")        # saving the config reloaded it
    body = client.get("/api/trading/handoff", params={"symbol": "USO", "side": "buy", "qty": 1}).json()
    assert body["links"][0]["id"] == "robinhood" and body["links"][0]["mine"] is True
    assert client.put("/api/config", json={"trading": {"my_broker_app": "none"}}).status_code == 200
