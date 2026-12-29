"""Hand a trade to the person's own broker ("Trade it with my own broker").

TankerWatch never sends an order through anything in this module. It builds plain words that describe a
trade (``BUY 10 USO at market ...``) plus one link per well-known broker app that opens that broker's page
for the symbol. The person types the amount in the broker's own screen and presses the broker's own button.

Rules that bind here (docs/TRADING_RISK.md):

* R1/R2: only the cash oil funds in :data:`tankerwatch.config.TRADABLE_ALLOWED` (USO, BNO), long-only. A
  ``short`` / ``sell_short`` side, or any other symbol, is a ``ValueError``; a plain ``sell`` closes a long.
* R5: a hand-off built from a bot order echoes whether a briefing sat behind it (``source.has_briefing``). A
  hand-off the person typed in by hand carries a warning saying no briefing sits behind it.
* No link at all for a trade made on simulated data, in a replay, or never filled, nor for a buy while the current
  briefing is not ready (``blocked``; decided in ``api.api_trading_handoff``).
* R7 is untouched: these links never move TankerWatch's own money and never carry a key.

URL shapes: the templates below were written from public knowledge of each broker's website and were NOT
verified from this sandbox (its network is restricted). The UI copy therefore says "if the page does not open
on the symbol, search for it". Every URL is built only from a whitelisted symbol via these templates; no
user-typed text ever reaches a URL.
"""
from __future__ import annotations

from typing import Any, Optional

from ..config import TRADABLE_ALLOWED

#: Standing note every broker shares: nothing in TankerWatch types the amount for the person.
_YOU_TYPE = "You type the amount yourself in the broker's own screen."

#: Hedge every link shares: the URL shapes were never checked from this sandbox.
_HEDGE = "Should open the trade page for this fund. If it does not, search for USO or BNO there. "

#: Ordered: id -> {name, url template, note}. ``{symbol}`` is upper-case, ``{symbol_lower}`` lower-case.
BROKER_APPS: dict[str, dict[str, str]] = {
    "alpaca": {"name": "Alpaca", "url": "https://app.alpaca.markets/trade/{symbol}",
               "note": "Switch the dashboard to Paper at the top while you are practising. " + _HEDGE + _YOU_TYPE},
    "robinhood": {"name": "Robinhood", "url": "https://robinhood.com/stocks/{symbol}",
                  "note": _HEDGE + _YOU_TYPE},
    "webull": {"name": "Webull", "url": "https://www.webull.com/quote/nysearca-{symbol_lower}",
               "note": _HEDGE + _YOU_TYPE},
    "schwab": {"name": "Charles Schwab", "url": "https://client.schwab.com/app/trade/tom/#/trade?Symbol={symbol}",
               "note": _HEDGE + _YOU_TYPE},
    "fidelity": {"name": "Fidelity", "url": "https://digital.fidelity.com/ftgw/digital/trade-equity?SYMBOL={symbol}",
                 "note": _HEDGE + _YOU_TYPE},
    "etrade": {"name": "E*TRADE", "url": "https://us.etrade.com/etx/mm/trade?symbol={symbol}",
               "note": _HEDGE + _YOU_TYPE},
    "ibkr": {"name": "Interactive Brokers", "url": "https://portal.interactivebrokers.com/",
             "note": "Should open the Client Portal. Search for USO or BNO there. " + _YOU_TYPE},
}

#: Values ``trading.my_broker_app`` may take.
MY_BROKER_CHOICES: tuple[str, ...] = ("none", *BROKER_APPS.keys())

#: Plain footer the UI shows under the buttons (kept here so the API and the docs say the same thing).
FOOTER = ("These buttons only open your broker's page for the symbol. You type the amount and press the "
          "broker's own button. TankerWatch sends nothing through them.")

#: Many broker accounts lend by default ("margin"), and the size was worked out for a $100,000 practice account.
CASH_ONLY = ("Never borrow: buy only what the cash in your own account can pay for, and do not use margin. This size was "
             "worked out for a $100,000 practice account, so it may be far too big for yours.")

#: Why a trade may not be copied to a real account at all.
MADE_UP = ("It rests on made-up data (simulation), so there is nothing real behind it. Copying it would risk real "
           "money on an invented signal. The broker buttons appear only in live mode.")
REPLAY = "This trade was made in a replay of past days, so its price is long gone. It cannot be copied to a broker."
NOT_FILLED = "This order never went through here, so there is no trade to copy."

_SIDES = {"buy": "BUY", "sell": "SELL"}


def _symbol(symbol: Any) -> str:
    sym = str(symbol or "").strip().upper()
    if sym not in TRADABLE_ALLOWED:
        raise ValueError(f"only {' and '.join(TRADABLE_ALLOWED)} can be handed to a broker (R1/R2: cash oil funds, "
                         f"long-only); got '{sym or '?'}'")
    return sym


def _side(side: Any) -> str:
    s = str(side or "").strip().lower()
    if s not in _SIDES:
        raise ValueError("side must be 'buy' or 'sell' (selling short is never allowed: R1/R2); got "
                         f"'{s or '?'}'")
    return s


def _qty(qty: Any) -> int:
    try:
        q = float(qty)
    except (TypeError, ValueError):
        raise ValueError("qty must be a positive whole number of shares") from None
    if q <= 0 or q != int(q):
        raise ValueError("qty must be a positive whole number of shares")
    return int(q)


def broker_url(app_id: str, symbol: str) -> str:
    """The broker's page for a whitelisted ``symbol`` (ValueError on an unknown app or symbol)."""
    sym = _symbol(symbol)
    if app_id not in BROKER_APPS:
        raise ValueError(f"unknown broker app '{app_id}'")
    return BROKER_APPS[app_id]["url"].format(symbol=sym, symbol_lower=sym.lower())


def build_handoff(symbol: str, side: str, qty: float, price: float | None = None, my_broker: str | None = None,
                  source: dict | None = None, blocked: str | None = None, extra: list[str] | None = None) -> dict[str, Any]:
    """Plain words + broker links for one trade. See the module docstring for the rules.

    ``blocked`` is the reason this trade must not be copied to a real account: the words stay, the links go.
    ``extra`` warnings come first."""
    sym = _symbol(symbol)
    sd = _side(side)
    q = _qty(qty)
    px = float(price) if price is not None and float(price) > 0 else None
    notional = round(q * px, 2) if px is not None else None
    text = f"{_SIDES[sd]} {q:,} {sym} at market"
    if notional is not None:
        text += f", about ${notional:,.0f} at the last price"
    else:
        text += " (no recent price to say what it is worth)"

    mine = (my_broker or "none").strip().lower()
    if mine not in MY_BROKER_CHOICES:
        mine = "none"
    links: list[dict[str, Any]] = []
    for app_id, app in (() if blocked else BROKER_APPS.items()):
        entry = {"id": app_id, "name": app["name"], "url": broker_url(app_id, sym), "note": app["note"]}
        if app_id == mine:
            entry["mine"] = True
            links.insert(0, entry)
        else:
            links.append(entry)

    src: dict[str, Any] = dict(source) if source else {"kind": "typed"}
    warnings: list[str] = list(extra or [])
    if sd == "buy":
        warnings.append(CASH_ONLY)
    if src.get("kind") == "typed":
        warnings.append("This is your own idea, not the bot's: no briefing sits behind it.")
    elif "has_briefing" in src and not src.get("has_briefing"):
        warnings.append("No briefing was stored with this order, so the 'why' behind it is missing.")
    if notional is None:
        warnings.append("TankerWatch has no recent price for this fund, so it cannot say what the trade is worth.")
    warnings.append("The price you get at your broker will differ from the price TankerWatch saw.")
    warnings.append(FOOTER)

    return {"symbol": sym, "side": sd, "qty": q, "price": px, "notional": notional, "text": text,
            "links": links, "warnings": [] if blocked else warnings, "source": src, "blocked": blocked}
