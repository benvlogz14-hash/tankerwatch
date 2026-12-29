"""The Race: the two best rules from the arena and two from the textbooks and the week-ahead call on live prices, with pretend money. It only watches: no orders, no advice.

Every pot starts with $1,000, half for USO and half for BNO. After each finished trading day every rule says what share it wants in the
fund. That wish is written down before the next price is known, trades one day later and costs 0.15 % per dollar traded, as in the arena.
Beside them: a pot that just holds, and 100 copies of each rule that trade on the wrong days (the luck check).
Live mode only: made-up prices never count. The journal lives in the live database (kv ``race:journal``).
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from .week import HOLD_DAYS, drop, week_call

log = logging.getLogger("tankerwatch.race")
KEY, POT, FUNDS, COST = "race:journal", 1000.0, ("USO", "BNO"), 0.0015
WARMUP, CHECK_DAYS, FULL_DAYS, COPIES = 1000, 10, 63, 100
SHIFTS = np.random.default_rng(1).integers(40, 700, COPIES)


def hold(p: pd.Series) -> pd.Series:
    return p * 0 + 1.0


def calm_down(p: pd.Series) -> pd.Series:
    """Donald's ``calm_down_days``: less oil when recent falls are wilder than normal."""
    down = p.pct_change().clip(upper=0) ** 2
    parts = [(down.rolling(1000, min_periods=n).mean() / down.rolling(n).mean()).clip(0, 1) for n in (40, 60, 120)]
    return (sum(parts) / 3).fillna(0)


def calm_market(p: pd.Series) -> pd.Series:
    """Donald's ``calm_market``: less oil when prices swing more than normal, up or down."""
    move = p.pct_change() ** 2
    parts = [((move.rolling(1000, min_periods=n).mean() / move.rolling(n).mean()).clip(0, 1) ** 2) for n in (10, 20, 40)]
    return (sum(parts) / 3).fillna(0)


def new_high(p: pd.Series) -> pd.Series:
    """Textbook trend rule: buy at a new 55-day high, sell at a new 20-day low (``results/arena/exam/library``). Settings as published."""
    up, out = p > p.rolling(55).max().shift(1), p < p.rolling(20).min().shift(1)
    return pd.Series(np.where(up, 1.0, np.where(out, 0.0, np.nan)), p.index).ffill().fillna(0)


def pays_you(c: pd.Series) -> pd.Series:
    """Textbook rule: own oil only while the next futures month is cheaper than this one, so the fund gains when it switches.
    ``c`` is next month / this month - 1 (``curve``), not the fund price."""
    return (c < 0).astype(float)


RULES: dict[str, tuple[str, str, Callable[[pd.Series], pd.Series]]] = {
    "hold": ("Just holding", "Buys on day one and never touches it. This is the one to beat.", hold),
    "calm_down": ("Calm-down rule", "Owns less oil when recent drops are wilder than normal.", calm_down),
    "calm_market": ("Calm-market rule", "Owns less oil when prices swing more than normal, up or down.", calm_market),
    "new_high": ("New-high rule", "Buys when oil hits a 55-day high, sells at a 20-day low. Often owns nothing.", new_high),
    "curve": ("Curve rule", "Owns oil only while next month's oil is cheaper than this month's.", pays_you),
    "week": ("Week-ahead call", "Holds oil, but steps out for a week when its rules call a drop.", week_call)}


def expiry(root: str, year: int, month: int) -> date:
    """Last trading day of a delivery month, weekends only (a holiday moves it by a day or two; ``curve`` leaves early anyway)."""
    y, m = (year, month - 1) if month > 1 else (year - 1, 12)
    if root == "CL":                       # US oil: 3 business days before the 25th of the month before
        d = date(y, m, 25)
        while d.weekday() > 4:
            d -= timedelta(days=1)
        return (pd.Timestamp(d) - pd.offsets.BDay(3)).date()
    return (pd.Timestamp(y, m, 1) - pd.offsets.BDay(1)).date()   # Brent: last business day of the second month before


def months(root: str, day: date, n: int = 5) -> list[tuple[str, date]]:
    """The next ``n`` delivery months still trading a week after ``day``: Yahoo symbol and last trading day."""
    out, y, m = [], day.year, day.month
    while len(out) < n:
        e = expiry(root, y, m)
        if e > day + timedelta(days=6):
            out.append((f"{root}{'FGHJKMNQUVXZ'[m - 1]}{y % 100:02d}.NYM", e))
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)
    return out


def curve(root: str, closes: dict[str, pd.Series], days: list[date]) -> pd.Series:
    """next month / this month - 1 for each day where both prices are there."""
    out = {}
    for d in days:
        a, b = (closes.get(s, pd.Series(dtype=float)).get(d) for s, _ in months(root, d, 2))
        if a and b:
            out[d] = b / a - 1
    return pd.Series(out, dtype=float)


def growth(wish: np.ndarray, ret: np.ndarray) -> np.ndarray:
    """Daily results. ``wish[t]`` is traded at the close of day t+1 and earns from then on. Same sums as the arena."""
    lag = np.zeros_like(wish); lag[2:] = wish[:-2]; prev = np.zeros_like(lag); prev[1:] = lag[:-1]
    return lag * ret.reshape(-1, *([1] * (wish.ndim - 1))) - np.abs(lag - prev) * COST


def is_late(d: date, now: datetime) -> bool:
    """True when the next weekday's close had already passed: the wish of day d is traded there. A holiday can only make this stricter."""
    n = d + timedelta(days=1)
    while n.weekday() > 4:
        n += timedelta(days=1)
    return now >= datetime(n.year, n.month, n.day, 20, tzinfo=timezone.utc)


def record(journal: dict[str, Any], prices: dict[str, pd.Series], now: datetime, curves: dict[str, pd.Series] | None = None) -> int:
    """Write down the wishes for every finished day not in the journal yet, also one whose price came in late (marked ``late``).
    Old entries never change. Returns how many were added."""
    p = pd.DataFrame(prices).dropna()
    if set(p.columns) != set(FUNDS) or len(p) < WARMUP:
        raise ValueError(f"the race needs {WARMUP} days of prices for {' and '.join(FUNDS)}, got {len(p)}")
    days = journal.setdefault("days", {}); start = journal.get("start")
    new = [d for d in p.index if (d.isoformat() >= start and d.isoformat() not in days if start else d == p.index[-1])]
    if curves is not None and new and not is_late(new[-1], now + timedelta(hours=2)) and any(new[-1] not in curves.get(f, pd.Series(dtype=float)).index for f in FUNDS):
        new = new[:-1]                     # the newest day still lacks a futures price: try again next hour, until two hours before it would be late
    if not new:
        return 0
    journal.setdefault("start", new[0].isoformat()); wishes = {f: {k: r[2](p[f]) for k, r in RULES.items() if k != "curve"} for f in FUNDS}
    for d in new:
        days[d.isoformat()] = {"saved": now.isoformat(timespec="seconds"), "late": is_late(d, now),
                               **{f: {"price": round(float(p[f][d]), 4), **{k: round(float(w[d]), 4) for k, w in wishes[f].items()}} for f in FUNDS}}
    calls = {f: drop(p[f]) for f in FUNDS}
    for d in new:
        days[d.isoformat()]["drop"] = {f: bool(calls[f][d]) for f in FUNDS}
    for f in FUNDS:                        # the curve rule: without a futures price it keeps what it had, and the day is marked
        w = pays_you((curves or {}).get(f, pd.Series(dtype=float)))
        for d in new:
            before = [x for x in days if x < d.isoformat()]; seen = d in w.index
            days[d.isoformat()][f]["curve"] = float(w[d]) if seen else days[max(before)][f].get("curve", 0.0) if before else 0.0
            if not seen:
                days[d.isoformat()]["no_curve"] = True
    return len(new)


def _history() -> np.ndarray:
    return np.array([int(x) for x in Path(__file__).with_name("curve_history.txt").read_text().strip()], float)


def standings(journal: dict[str, Any], prices: dict[str, pd.Series] | None = None) -> dict[str, Any]:
    """The pots, from the journal's wishes. ``prices`` (fresh, split-adjusted) give the returns and the luck copies."""
    days = journal.get("days", {}); idx = sorted(days); n = len(idx); traded = max(0, n - 2)
    stage = "waiting" if not n else "checking" if traded < CHECK_DAYS else "running" if traded < FULL_DAYS else "done"
    out: dict[str, Any] = {"stage": stage, "start": journal.get("start"), "days": n, "days_traded": traded, "check_days": CHECK_DAYS, "full_days": FULL_DAYS, "dates": idx, "pots": []}
    if not n:
        return out
    full = pd.DataFrame(prices).dropna() if prices else pd.DataFrame({f: {date.fromisoformat(d): days[d][f]["price"] for d in idx} for f in FUNDS})
    ds = [date.fromisoformat(d) for d in idx]; have = [d in full.index for d in ds]
    ret = {f: (full[f].reindex(ds).pct_change(fill_method=None).fillna(0).to_numpy(float)) for f in FUNDS}
    for k, (label, about, fn) in RULES.items():
        res = np.mean([growth(np.array([days[d][f].get(k, 0.0) for d in idx], float), ret[f]) for f in FUNDS], 0); eq = POT * np.cumprod(1 + res); luck = None
        if k != "hold" and prices and traded >= 1 and all(have):
            at = full.index.get_indexer(ds)
            if k == "curve":               # its lucky copies follow the real on and off pattern of 1985-2024, each from another day
                past = _history(); same = past[(np.arange(n)[:, None] + SHIFTS * 11) % len(past)]; copies = {f: same for f in FUNDS}
            else:
                w = {f: fn(full[f]).to_numpy(float) for f in FUNDS}; copies = {f: np.column_stack([w[f][np.maximum(at - s, 0)] for s in SHIFTS]) for f in FUNDS}
            c = np.mean([growth(copies[f], ret[f]) for f in FUNDS], 0); luck = int((eq[-1] > POT * np.prod(1 + c, 0)).sum())
        out["pots"].append({"id": k, "label": label, "about": about, "money": round(float(eq[-1]), 2), "line": [round(float(x), 2) for x in eq], "beats_copies": luck,
                            "worst_fall": round(float((1 - eq / np.maximum.accumulate(np.append(POT, eq))[1:]).max()), 4), "in_oil": {f: days[idx[-1]][f].get(k, 0.0) for f in FUNDS}})
    h, v = out["pots"][0]["money"], journal.get("verdict"); out["verdict"] = v
    for x in out["pots"][1:]:
        x["ahead"] = round(x["money"] - h, 2); x["passed"] = bool(v and v.get(x["id"], {}).get("passed"))
    holes = [f"{a} to {b}" for a, b in zip(idx, idx[1:]) if (date.fromisoformat(b) - date.fromisoformat(a)).days > 5]
    lost = sorted({d.isoformat() for x in (prices or {}).values() for d in x.index if idx[0] < d.isoformat() < idx[-1]} - set(idx))
    wild = [d for i, d in enumerate(idx) if any(abs(ret[f][i]) > 0.2 for f in FUNDS)]
    out["health"] = {"late_days": sum(bool(days[d]["late"]) for d in idx), "holes": holes, "wild_days": wild, "prices_missing": have.count(False), "lost_days": lost, "no_curve": sum(bool(days[d].get("no_curve")) for d in idx), "last_saved": days[idx[-1]]["saved"]}
    out["health"]["ok"] = not (holes or wild or lost or out["health"]["no_curve"] or have.count(False) or out["health"]["late_days"])
    return out


def week_view(journal: dict[str, Any], prices: dict[str, pd.Series] | None = None) -> dict[str, Any] | None:
    """The latest week-ahead call in plain words, and how the drop calls so far turned out: bought or sold at the next close, checked five closes later."""
    days = journal.get("days", {}); idx = sorted(d for d in days if "drop" in days[d])
    if not idx:
        return None
    right = done = fell = every = 0
    for f in FUNDS:
        s = (prices or {}).get(f); s = pd.Series({date.fromisoformat(d): days[d][f]["price"] for d in sorted(days)}) if s is None else s
        for d in idx:
            i = s.index.get_indexer([date.fromisoformat(d)])[0]
            if i >= 0 and i + 1 + HOLD_DAYS < len(s):
                down = s.iloc[i + 1 + HOLD_DAYS] < s.iloc[i + 1]; every += 1; fell += down
                if days[d]["drop"][f]:
                    done += 1; right += down
    last = days[idx[-1]]
    return {"day": idx[-1], "drop": last["drop"], "own": {f: last[f]["week"] for f in FUNDS}, "calls_checked": int(done), "calls_right": int(right), "moments": int(every), "moments_down": int(fell)}


def judge(journal: dict[str, Any], prices: dict[str, pd.Series]) -> bool:
    """Write the day-63 verdict down, once, and only when every price it needs is there. True when it was written now."""
    idx = sorted(journal.get("days", {}))[:FULL_DAYS + 2]
    if "verdict" in journal or len(idx) < FULL_DAYS + 2:
        return False
    s = standings({"start": journal["start"], "days": {d: journal["days"][d] for d in idx}}, prices)
    if s["health"]["prices_missing"] or any(x["beats_copies"] is None for x in s["pots"][1:]):
        return False
    journal["verdict"] = {"day": idx[-1], "hold": s["pots"][0]["money"], **{x["id"]: {"money": x["money"], "beats_copies": x["beats_copies"],
                          "passed": x["ahead"] > 0 and x["beats_copies"] >= 95} for x in s["pots"][1:]
                          if x["id"] in journal["days"][idx[0]]["USO"]}}      # a rule that joined later gets no verdict
    return True


_lock = asyncio.Lock(); _prices: dict[str, pd.Series] = {}; _error: str | None = None


async def fetch(today: date) -> dict[str, pd.Series]:
    """Ten years of daily closes for both funds, finished days only."""
    from ..ingest.prices import PricesConnector
    conn = PricesConnector(); out = {}
    for f in FUNDS:
        rows = await conn.fetch_history(f, 2500); s = pd.Series({r.ts.date(): float(r.close) for r in rows if r.ts.date() < today and r.close and r.close > 0}, dtype=float); out[f] = s.sort_index()
    return out


async def fetch_curves(today: date) -> dict[str, pd.Series]:
    """This and next month's futures price gap for both oils over the last weeks. A month that fails to load is left out."""
    from ..ingest.prices import PricesConnector
    conn = PricesConnector(); out = {}
    for f, root in (("USO", "CL"), ("BNO", "BZ")):
        closes = {}
        for sym, _ in months(root, today - timedelta(days=12), 5):
            try:
                rows = await conn.fetch_history(sym, 30); closes[sym] = pd.Series({r.ts.date(): float(r.close) for r in rows if r.ts.date() < today and r.close and r.close > 0}, dtype=float)
            except Exception as e:  # noqa: BLE001
                log.info("race: no price for %s: %s", sym, type(e).__name__)
        out[f] = curve(root, closes, sorted(set().union(*[s.index for s in closes.values()])) if closes else [])
    return out


async def step(db: Any, now: datetime | None = None) -> int:
    """One check, once an hour from the scheduler in live mode. Never raises: a missing price is shown on the screen."""
    global _prices, _error
    now = now or datetime.now(timezone.utc)
    async with _lock:
        try:
            journal = json.loads(await db.get_kv(KEY) or "{}"); last = max(journal.get("days", {}) or [""]); due = now.date() - timedelta(days=1)
            if _prices and last >= due.isoformat():
                return 0
            fresh = await fetch(now.date()); added = record(journal, fresh, now, await fetch_curves(now.date())); judged = judge(journal, fresh); _prices, _error = fresh, None
            if added or judged:
                await db.set_kv(KEY, json.dumps(journal))
            return added
        except Exception as e:  # noqa: BLE001
            _error = f"{type(e).__name__}: {e}"[:200]; log.warning("race: %s", _error); return 0


async def status(db: Any, live: bool) -> dict[str, Any]:
    if not live:
        return {"stage": "off", "live": False, "pots": [], "days": 0, "error": None, "check_days": CHECK_DAYS, "full_days": FULL_DAYS}
    j = json.loads(await db.get_kv(KEY) or "{}"); out = standings(j, _prices or None); out.update(live=True, error=_error, week=week_view(j, _prices or None))
    if out.get("health"):
        out["health"]["stale"] = (datetime.now(timezone.utc).date() - date.fromisoformat(out["dates"][-1])).days > 5; out["health"]["ok"] &= not out["health"]["stale"]
    return out
