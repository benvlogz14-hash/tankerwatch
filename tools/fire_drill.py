"""Fire drill: the crashes of 2008, 2014 and 2020 through the app's own code, day by day, in a temporary folder.

Two parts are drilled, each with the real modules and nothing real around them (no internet, no key, no real account):
  the Race            trading/race.py writes its wishes every night from prices up to that day only. A computer that is off for some days and
                      a restart in the middle are part of the drill.
  the practice bot    trading/bot.py with its broker and risk rules owns oil when the crash begins, and hears nothing but "buy" all the way
                      down (the worst case: every signal is wrong). One more run falls to zero.
Prices: the fund-like US oil price (until April 2024, no Brent fund exists for these years, so Brent's own price stands in for BNO).
Not drilled: ships and news (there are none for those years), the curve rule (no futures prices here) and real brokers.
    python tools/fire_drill.py
Exit code 0 = every check is OK.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tankerwatch import models  # noqa: E402
from tankerwatch.config import Settings  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import PricePoint, Signal  # noqa: E402
from tankerwatch.trading import bot as bot_mod, race  # noqa: E402

CRASHES = {"2008": ("2008-07-01", "2009-02-27"), "2014": ("2014-06-20", "2015-03-20"), "2020": ("2020-01-06", "2020-05-01")}
bad = 0


def check(ok: bool, text: str) -> None:
    global bad
    bad += not ok
    print(f"  {'OK ' if ok else 'BAD'}  {text}")


def prices() -> dict[str, pd.Series]:
    out = {}
    for fund, name in (("USO", "wti-fund-like"), ("BNO", "brent-daily")):
        s = pd.read_csv(ROOT / f"results/blind/{name}.csv", index_col=0).iloc[:, 0].dropna()
        s.index = [date.fromisoformat(d) for d in s.index]
        out[fund] = s[s > 0].astype(float)
    return out


async def drill_race(name: str, all_prices: dict[str, pd.Series], folder: str) -> None:
    a, b = (date.fromisoformat(d) for d in CRASHES[name])
    known = {f: s[(s.index >= a - timedelta(days=365 * 7)) & (s.index <= b)] for f, s in all_prices.items()}

    async def fetch(today: date) -> dict[str, pd.Series]:
        return {f: s[s.index < today] for f, s in known.items()}

    async def no_curves(today: date) -> dict[str, pd.Series]:
        d = max(max(s[s.index < today].index) for s in known.values())
        return {f: pd.Series({d: 0.01}) for f in race.FUNDS}

    real = race.fetch, race.fetch_curves
    race.fetch, race.fetch_curves, race._prices = fetch, no_curves, {}
    db = Database(f"{folder}/race-{name}.sqlite")
    await db.connect()
    try:
        both = [d for d in known["USO"].index if d >= a and d in known["BNO"].index]
        off = set(pd.date_range(both[len(both) // 3], periods=6).date)            # nobody at home for six days
        written: dict[str, str] = {}
        changed = 0
        day = a + timedelta(days=1)
        while day <= b + timedelta(days=1):
            if day not in off:
                if day == both[len(both) // 2]:
                    await db.close(); await db.connect(); race._prices = {}      # the app is restarted
                await race.step(db, datetime.combine(day, time(1), timezone.utc))
                days = json.loads(await db.get_kv(race.KEY) or "{}").get("days", {})
                now = {k: json.dumps(v, sort_keys=True) for k, v in days.items()}
                changed += sum(now.get(k) != v for k, v in written.items())
                written = now
            day += timedelta(days=1)
        journal = json.loads(await db.get_kv(race.KEY) or "{}")
        days = journal["days"]
        s = race.standings(journal, known)
        wishes = [days[d][f][k] for d in days for f in race.FUNDS for k in race.RULES]
        late = [d for d in days if days[d]["late"]]
        check(sorted(days) == [d.isoformat() for d in both], f"all {len(both)} trading days are written down, also after six days off and a restart")
        check(changed == 0, "no written line ever changed")
        check(0 < len(late) <= 5, f"the days written too late are marked ({len(late)})")
        check(min(wishes) >= 0 and max(wishes) <= 1, "no rule ever wished for less than nothing or more than all it has (never short, never borrow)")
        check(all(min(p["line"]) > 0 for p in s["pots"]), "no pot went to zero or below")
        hold = s["pots"][0]
        print(f"        {'':16} $1,000 becomes  worst fall  least oil owned")
        for p in s["pots"]:
            least = min(sum(days[d][f][p["id"]] for f in race.FUNDS) / 2 for d in days)
            print(f"        {p['label']:16} {p['money']:14,.0f}  {p['worst_fall']:10.0%}  {least:15.0%}")
        out = [p for p in s["pots"] if p["id"] in ("calm_down", "calm_market", "new_high", "week")]
        check(all(p["worst_fall"] < hold["worst_fall"] for p in out), "every drilled rule fell less than just holding")
    finally:
        race.fetch, race.fetch_curves = real
        await db.close()


async def drill_bot(name: str, line: pd.Series, folder: str) -> None:
    async def ready(db, symbol):
        return {"ready": True, "symbol": symbol, "blockers": [], "summary": "fire drill", "ts": models.utcnow().isoformat()}

    real, bot_mod.build_briefing = bot_mod.build_briefing, ready
    settings = Settings(path=Path(folder) / f"{name}.yaml")
    db = Database(f"{folder}/bot-{name}.sqlite")
    await db.connect()
    try:
        tb = bot_mod.TradingBot(db, settings)
        first = datetime.combine(line.index[0], time(20), timezone.utc)
        models.set_clock_offset(first - models.realnow())
        await tb.connect()
        await tb.start()
        money, owned, cash = [], [], []
        for d, p in line.items():
            ts = datetime.combine(d, time(20), timezone.utc)
            models.set_clock_offset(ts - models.realnow())
            await tb.on_price("price", PricePoint(symbol="USO", ts=ts, close=float(p), source="drill"))
            await tb.on_signal("signal", Signal(ts=ts, name="drill", value=1.0, direction="long", strength=1.0, components={}, explanation="drill"))
            pf = await tb.portfolio()
            money.append(pf.equity); cash.append(pf.cash)
            owned.append(sum(x.qty * (x.market_price or 0) for x in pf.positions) / pf.equity if pf.equity > 0 else 0.0)
        fall = 1 - min(money) / max(money)
        print(f"        ${settings.data['trading']['starting_cash']:,.0f} becomes ${money[-1]:,.0f}, worst fall {fall:.0%} (oil itself {1 - (line / line.cummax()).min():.0%}). "
              f"Owned at the end: {owned[-1]:.0%} oil. {tb.halt_reason if tb.halted else 'The bot is still running.'}")
        check(max(owned) > 0.9, "the bot did buy")
        check(min(cash) >= -1e-6 and max(owned) <= 1 + 1e-6, "it never borrowed")
        check(min(money) >= 0, "the account never went below zero")
        check(tb.halted, "the brake or the zero rule stopped it")
        check(owned[-1] < 1e-9, "after stopping it owns no oil any more")
        orders = len(await db.orders(limit=10_000))
        await tb.on_signal("signal", Signal(ts=models.utcnow(), name="drill", value=1.0, direction="long", strength=1.0, components={}, explanation="drill"))
        check(len(await db.orders(limit=10_000)) == orders, "once stopped it does not buy again by itself")
    finally:
        models.set_clock_offset(None)
        bot_mod.build_briefing = real
        await db.close()


async def main() -> int:
    logging.disable(logging.CRITICAL)
    all_prices = prices()
    with tempfile.TemporaryDirectory(prefix="tw-fire-drill-") as folder:
        for name, (a, b) in CRASHES.items():
            print(f"\n{name}: the Race"); await drill_race(name, all_prices, folder)
            s = all_prices["USO"]; s = s[(s.index >= date.fromisoformat(a)) & (s.index <= date.fromisoformat(b))]
            print(f"{name}: the practice bot, told to buy all the way down"); await drill_bot(name, s, folder)
        print("\nThe worst case, made up: oil goes to zero")
        days = pd.bdate_range("2027-01-04", periods=12).date
        await drill_bot("zero", pd.Series([80, 78, 60, 40, 20, 10, 5, 1, .1, .01, .01, .01], days, dtype=float), folder)
    print(f"\n{'Every check is OK.' if not bad else f'{bad} check(s) are BAD.'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
