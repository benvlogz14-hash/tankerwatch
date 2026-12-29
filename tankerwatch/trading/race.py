"""The Race: the two best rules from the arena and one from the textbooks on live prices, with pretend money. It only watches: no orders, no advice.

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
from typing import Any, Callable

import numpy as np
import pandas as pd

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


RULES: dict[str, tuple[str, str, Callable[[pd.Series], pd.Series]]] = {
    "hold": ("Just holding", "Buys on day one and never touches it. This is the one to beat.", hold),
    "calm_down": ("Calm-down rule", "Owns less oil when recent drops are wilder than normal.", calm_down),
    "calm_market": ("Calm-market rule", "Owns less oil when prices swing more than normal, up or down.", calm_market),
    "new_high": ("New-high rule", "Buys when oil hits a 55-day high, sells at a 20-day low. Often owns nothing.", new_high)}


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


def record(journal: dict[str, Any], prices: dict[str, pd.Series], now: datetime) -> int:
    """Write down the wishes for every finished day not in the journal yet, also one whose price came in late (marked ``late``).
    Old entries never change. Returns how many were added."""
    p = pd.DataFrame(prices).dropna()
    if set(p.columns) != set(FUNDS) or len(p) < WARMUP:
        raise ValueError(f"the race needs {WARMUP} days of prices for {' and '.join(FUNDS)}, got {len(p)}")
    days = journal.setdefault("days", {}); start = journal.get("start")
    new = [d for d in p.index if (d.isoformat() >= start and d.isoformat() not in days if start else d == p.index[-1])]
    if not new:
        return 0
    journal.setdefault("start", new[0].isoformat()); wishes = {f: {k: r[2](p[f]) for k, r in RULES.items()} for f in FUNDS}
    for d in new:
        days[d.isoformat()] = {"saved": now.isoformat(timespec="seconds"), "late": is_late(d, now),
                               **{f: {"price": round(float(p[f][d]), 4), **{k: round(float(w[d]), 4) for k, w in wishes[f].items()}} for f in FUNDS}}
    return len(new)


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
            at = full.index.get_indexer(ds); w = {f: fn(full[f]).to_numpy(float) for f in FUNDS}
            c = np.mean([growth(np.column_stack([w[f][np.maximum(at - s, 0)] for s in SHIFTS]), ret[f]) for f in FUNDS], 0); luck = int((eq[-1] > POT * np.prod(1 + c, 0)).sum())
        out["pots"].append({"id": k, "label": label, "about": about, "money": round(float(eq[-1]), 2), "line": [round(float(x), 2) for x in eq], "beats_copies": luck,
                            "worst_fall": round(float((1 - eq / np.maximum.accumulate(np.append(POT, eq))[1:]).max()), 4), "in_oil": {f: days[idx[-1]][f].get(k, 0.0) for f in FUNDS}})
    h, v = out["pots"][0]["money"], journal.get("verdict"); out["verdict"] = v
    for x in out["pots"][1:]:
        x["ahead"] = round(x["money"] - h, 2); x["passed"] = bool(v and v.get(x["id"], {}).get("passed"))
    holes = [f"{a} to {b}" for a, b in zip(idx, idx[1:]) if (date.fromisoformat(b) - date.fromisoformat(a)).days > 5]
    lost = sorted({d.isoformat() for x in (prices or {}).values() for d in x.index if idx[0] < d.isoformat() < idx[-1]} - set(idx))
    wild = [d for i, d in enumerate(idx) if any(abs(ret[f][i]) > 0.2 for f in FUNDS)]
    out["health"] = {"late_days": sum(bool(days[d]["late"]) for d in idx), "holes": holes, "wild_days": wild, "prices_missing": have.count(False), "lost_days": lost, "last_saved": days[idx[-1]]["saved"]}
    out["health"]["ok"] = not (holes or wild or lost or have.count(False) or out["health"]["late_days"])
    return out


def judge(journal: dict[str, Any], prices: dict[str, pd.Series]) -> bool:
    """Write the day-63 verdict down, once, and only when every price it needs is there. True when it was written now."""
    idx = sorted(journal.get("days", {}))[:FULL_DAYS + 2]
    if "verdict" in journal or len(idx) < FULL_DAYS + 2:
        return False
    s = standings({"start": journal["start"], "days": {d: journal["days"][d] for d in idx}}, prices)
    if s["health"]["prices_missing"] or any(x["beats_copies"] is None for x in s["pots"][1:]):
        return False
    journal["verdict"] = {"day": idx[-1], "hold": s["pots"][0]["money"], **{x["id"]: {"money": x["money"], "beats_copies": x["beats_copies"],
                          "passed": x["ahead"] > 0 and x["beats_copies"] >= 95} for x in s["pots"][1:]}}
    return True


_lock = asyncio.Lock(); _prices: dict[str, pd.Series] = {}; _error: str | None = None


async def fetch(today: date) -> dict[str, pd.Series]:
    """Ten years of daily closes for both funds, finished days only."""
    from ..ingest.prices import PricesConnector
    conn = PricesConnector(); out = {}
    for f in FUNDS:
        rows = await conn.fetch_history(f, 2500); s = pd.Series({r.ts.date(): float(r.close) for r in rows if r.ts.date() < today and r.close and r.close > 0}, dtype=float); out[f] = s.sort_index()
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
            fresh = await fetch(now.date()); added = record(journal, fresh, now); judged = judge(journal, fresh); _prices, _error = fresh, None
            if added or judged:
                await db.set_kv(KEY, json.dumps(journal))
            return added
        except Exception as e:  # noqa: BLE001
            _error = f"{type(e).__name__}: {e}"[:200]; log.warning("race: %s", _error); return 0


async def status(db: Any, live: bool) -> dict[str, Any]:
    if not live:
        return {"stage": "off", "live": False, "pots": [], "days": 0, "error": None, "check_days": CHECK_DAYS, "full_days": FULL_DAYS}
    j = json.loads(await db.get_kv(KEY) or "{}"); out = standings(j, _prices or None); out.update(live=True, error=_error)
    if out.get("health"):
        out["health"]["stale"] = (datetime.now(timezone.utc).date() - date.fromisoformat(out["dates"][-1])).days > 5; out["health"]["ok"] &= not out["health"]["stale"]
    return out
