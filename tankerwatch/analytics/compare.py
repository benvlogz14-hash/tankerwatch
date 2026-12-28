"""Compare screen backend: group days into cohorts (by oil move or by your own tags) and compare a fleet metric.

All days are UTC days. Cohorts within one grouping never overlap, so the groups being tested are separate samples.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable

from ..db import Database, _iso, replay_filter_for
from ..models import read_cap, utcnow
from .markets import OIL, daily_closes, latest_signal_name

METRICS: dict[str, dict[str, str]] = {
    "laden_bbl": {"label": "Laden bbl at sea", "unit": "bbl"},
    "floating_storage": {"label": "Floating storage", "unit": "bbl"},
    "loadings": {"label": "Loadings per day", "unit": "bbl/d"},
    "laden_speed": {"label": "Average laden speed", "unit": "kn"},
    "aircraft": {"label": "Aircraft count", "unit": "aircraft"},
    "signal": {"label": "Signal value", "unit": ""},
    "vessels": {"label": "Vessels tracked", "unit": "vessels"},
}
_REGION_COLUMN = {"laden_bbl": "laden_bbl", "floating_storage": "floating_storage_bbl",
                  "loadings": "loadings_bbl_per_day", "vessels": "vessels", "laden_speed": "avg_laden_speed_kn"}
# If fleet.py stores a whole-world row, use it alone; adding it to the regions would count every ship twice.
_WORLD_ROWS = {"global", "world", "all", "total"}
UNTAGGED = "untagged"
_HOUR, _TEN_MIN = 13, 15  # prefix lengths of an ISO timestamp

Series = dict[str, dict[int, float]]  # day -> {minute of day -> value}


# ---- metric history ----
def _midnight(day: date) -> str:
    return _iso(datetime.combine(day, datetime.min.time(), timezone.utc))


def _cap_end(end: str) -> str:
    """Never read past the (replay) clock: the spans below are ``ts < end``, so ``end`` is clamped to one microsecond
    past ``read_cap()``. Same ISO form ``db.py`` writes, so the string compare is a time compare; a row stamped exactly
    at the clock (``...T12:00:00+00:00``) sorts below ``...T12:00:00.000001+00:00`` and stays in, as ``db.py``'s
    ``ts <= cap`` keeps it (docs/REPLAY.md, "Leak check")."""
    return min(end, _iso(read_cap() + timedelta(microseconds=1)))


def _since(days: int) -> list[tuple[str, str]]:
    today = utcnow().date()
    return [(_midnight(today - timedelta(days=days)), _cap_end(_midnight(today + timedelta(days=1))))]


def _only(days: list[str]) -> list[tuple[str, str]]:
    return [(_midnight(d), _cap_end(_midnight(d + timedelta(days=1)))) for d in map(date.fromisoformat, days)]


async def _region_buckets(db: Database, metrics: list[str], spans: list[tuple[str, str]], width: int) -> dict[str, dict[str, float]]:
    """Every wanted region metric from one grouped pass per span: metric -> {time bucket -> world value}."""
    columns = ", ".join(f"AVG({_REGION_COLUMN[m]}) AS {m}" for m in metrics)
    grouped: dict[str, list[Any]] = defaultdict(list)
    part, pp = replay_filter_for(db, "replay_id", "region_stats")   # the history plus this replay's own rows only
    for start, end in spans:
        cur = await db.conn.execute(
            f"""SELECT substr(ts,1,{width}) AS b, region, AVG(laden_vessels) AS w, {columns}
                FROM region_stats WHERE ts>=? AND ts<? AND {part} GROUP BY b, region""", (start, end, *pp))
        for r in await cur.fetchall():
            grouped[r["b"]].append(r)
    out: dict[str, dict[str, float]] = {m: {} for m in metrics}
    for b, rows in grouped.items():
        rows = [r for r in rows if r["region"].lower() in _WORLD_ROWS][:1] or rows
        for m in metrics:
            known = [(r[m], r["w"] or 0) for r in rows if r[m] is not None]
            if m == "laden_speed":  # an average of averages has to be weighted by ships
                weight = sum(w for _, w in known)
                if weight:
                    out[m][b] = sum(v * w for v, w in known) / weight
            elif known:
                out[m][b] = sum(v for v, _ in known)
    return out


async def load_metrics(db: Database, metrics: Iterable[str], spans: list[tuple[str, str]], width: int = _HOUR) -> dict[str, Series]:
    metrics = list(dict.fromkeys(metrics))
    for m in metrics:
        if m not in METRICS:
            raise ValueError(f"metric must be one of {', '.join(METRICS)}")
    regional = [m for m in metrics if m in _REGION_COLUMN]
    buckets = await _region_buckets(db, regional, spans, width) if regional else {}
    name = await latest_signal_name(db) if "signal" in metrics else None
    spart, spp = replay_filter_for(db, "replay_id", "signals")
    for start, end in spans:
        if "aircraft" in metrics:
            cur = await db.conn.execute(
                f"""SELECT substr(key,10,{width}) AS b, AVG(CAST(value AS REAL)) AS v FROM kv
                    WHERE key>=? AND key<? GROUP BY b""", ("aircount:" + start, "aircount:" + end))
            buckets.setdefault("aircraft", {}).update({r["b"]: r["v"] for r in await cur.fetchall()})
        if name:
            cur = await db.conn.execute(
                f"SELECT substr(ts,1,{width}) AS b, AVG(value) AS v FROM signals WHERE name=? AND ts>=? AND ts<? AND {spart} GROUP BY b",
                (name, start, end, *spp))
            buckets.setdefault("signal", {}).update({r["b"]: r["v"] for r in await cur.fetchall()})
    out: dict[str, Series] = {}
    for m in metrics:
        series: Series = defaultdict(dict)
        for b, v in buckets.get(m, {}).items():
            series[b[:10]][int(b[11:13]) * 60 + (int(b[14]) * 10 if width == _TEN_MIN else 0)] = v
        out[m] = dict(series)
    return out


async def metric_series(db: Database, metric: str, days: int, width: int = _HOUR) -> Series:
    return (await load_metrics(db, [metric], _since(days), width))[metric]


# ---- days, tags and cohorts ----
def clean_tag(tag: str | None) -> str:
    tag = re.sub(r"\s+", " ", (tag or "")).strip()
    if len(tag) > 40:
        raise ValueError("a tag can be at most 40 characters")
    if tag.lower() == UNTAGGED:
        raise ValueError(f"{UNTAGGED!r} is reserved for days without a tag")
    if "," in tag or not tag.isprintable():
        raise ValueError("a tag cannot contain commas or control characters")
    return tag


async def set_tag(db: Database, day: str, tag: str | None) -> dict[str, str]:
    day = _day(day)
    tag = clean_tag(tag)
    await db.set_kv(f"daytag:{day}", tag)
    return {"date": day, "tag": tag}


async def get_tags(db: Database) -> dict[str, str]:
    cur = await db.conn.execute("SELECT key, value FROM kv WHERE key LIKE 'daytag:%' AND value<>''")
    return {r["key"][7:]: r["value"] for r in await cur.fetchall()}


def _day(s: str) -> str:
    try:
        return date.fromisoformat(s.strip()).isoformat()
    except ValueError:
        raise ValueError(f"not a date (YYYY-MM-DD): {s[:20]!r}") from None


def auto_labels(returns: dict[str, float], rule: str = "quantile", x: float = 2.0) -> dict[str, str]:
    """quantile: top fifth 'up day', bottom fifth 'down day', rest 'normal'. threshold: |return| > x% 'big move'."""
    if rule == "threshold":
        return {d: "big move" if abs(r) > x else "normal" for d, r in returns.items()}
    if rule != "quantile":
        raise ValueError("rule must be quantile or threshold")
    ranked = sorted(returns, key=lambda d: returns[d])
    k = len(ranked) // 5
    down, up = set(ranked[:k]), set(ranked[len(ranked) - k:]) if k else set()
    return {d: "down day" if d in down else "up day" if d in up else "normal" for d in ranked}


async def oil_returns(db: Database, days: int) -> dict[str, float]:
    closes = await daily_closes(db, OIL, days + 7)  # a week more, so the first day has a previous close
    first = (utcnow().date() - timedelta(days=days)).isoformat()
    return {d: (c / p - 1) * 100 for (_, p), (d, c) in zip(closes, closes[1:]) if p and d >= first}


async def list_days(db: Database, days: int = 60, rule: str = "quantile", x: float = 2.0) -> list[dict[str, Any]]:
    returns = await oil_returns(db, days)
    labels = auto_labels(returns, rule, x)
    tags = await get_tags(db)
    values = await load_metrics(db, METRICS, _since(days))
    today = utcnow().date()
    first = (today - timedelta(days=days)).isoformat()
    every = set(returns) | {d for d in tags if d >= first}
    for series in values.values():
        every |= set(series)
    return [{"date": d, "return_pct": returns.get(d), "auto": labels.get(d), "tag": tags.get(d),
             "partial": d == today.isoformat(),  # still being written, so left out of cohort statistics
             "metrics": {m: statistics.fmean(s[d].values()) if s.get(d) else None for m, s in values.items()}}
            for d in sorted(every, reverse=True)]


# ---- statistics ----
def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        for num in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                    -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 + num * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + num / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def welch_p(a: list[float], b: list[float]) -> float | None:
    """Two-sided p-value of Welch's t-test, or None when it is undefined. Like SciPy, 0 for two different constants."""
    if len(a) < 2 or len(b) < 2:
        return None
    va, vb = statistics.variance(a) / len(a), statistics.variance(b) / len(b)
    if va + vb == 0:
        return None if statistics.fmean(a) == statistics.fmean(b) else 0.0
    t2 = (statistics.fmean(a) - statistics.fmean(b)) ** 2 / (va + vb)
    df = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
    return _betainc(df / 2, 0.5, df / (df + t2))


def _verdict(a: dict, b: dict, p: float | None) -> str:
    if p is None:
        return "Not enough days, or no variation, to test this difference."
    if not a["std"] and not b["std"]:
        return "Every day within each group had the same value, so this is a fixed gap and not a statistical result."
    small = " Few days in one group, so treat it as a hint." if min(a["n"], b["n"]) < 10 else ""
    if p < 0.05:
        side = "higher" if b["mean"] > a["mean"] else "lower"
        return f"{b['name']!r} days ran {side} than {a['name']!r} days, by more than day-to-day noise usually explains." + small
    return f"No clear difference between {a['name']!r} and {b['name']!r} days." + small


async def compare_cohorts(db: Database, metric: str, cohorts: list[str], group: str = "move", days: int = 60,
                          rule: str = "quantile", x: float = 2.0) -> dict[str, Any]:
    series = await metric_series(db, metric, days)
    if group == "move":
        label = auto_labels(await oil_returns(db, days), rule, x)
    elif group == "tags":
        tags = await get_tags(db)
        label = {d: tags.get(d, UNTAGGED) for d in series}
    else:
        raise ValueError("group must be move or tags")
    names = list(dict.fromkeys(c.strip() for c in cohorts if c.strip())) or sorted(set(label.values()))
    today = utcnow().date().isoformat()  # a half-finished day would skew the averages
    daily = {d: statistics.fmean(v.values()) for d, v in series.items() if v and d != today}
    relative = bool(METRICS[metric]["unit"])  # a percentage means nothing for the signal, which crosses zero
    out = []
    for name in names:
        members = sorted(d for d, lab in label.items() if lab == name and d in daily)
        values = [daily[d] for d in members]
        profile = []
        for minute in sorted({m for d in members for m in series[d]}):
            at = [series[d][minute] for d in members if minute in series[d]]
            profile.append([minute, statistics.fmean(at), min(at), max(at), len(at)])
        week = []
        for d in members:
            before = daily.get((date.fromisoformat(d) - timedelta(days=7)).isoformat())
            if before is not None and not relative:
                week.append(daily[d] - before)
            elif before:
                week.append((daily[d] / before - 1) * 100)
        out.append({"name": name, "n": len(values), "dates": members, "profile": profile,
                    "mean": statistics.fmean(values) if values else None,
                    "median": statistics.median(values) if values else None,
                    "std": statistics.stdev(values) if len(values) > 1 else None,
                    "change_7d": statistics.fmean(week) if week else None})
    tests = []
    if out:
        base = out[0]
        for other in out[1:]:
            if not base["n"] or not other["n"]:
                continue
            p = welch_p([daily[d] for d in base["dates"]], [daily[d] for d in other["dates"]])
            diff = other["mean"] - base["mean"]
            tests.append({"a": base["name"], "b": other["name"], "diff": diff, "p": p, "text": _verdict(base, other, p),
                          "diff_pct": diff / abs(base["mean"]) * 100 if relative and base["mean"] else None})
    return {"mode": "cohort", "metric": metric, **METRICS[metric], "change_unit": "%" if relative else "", "excluded_today": label.get(today) in names, "group": group, "days": days, "cohorts": out, "tests": tests,
            "available": sorted(set(label.values()))}


async def compare_days(db: Database, metric: str, dates: list[str]) -> dict[str, Any]:
    picked = list(dict.fromkeys(_day(d) for d in dates if d.strip()))
    if not 2 <= len(picked) <= 6:
        raise ValueError("pick between 2 and 6 dates")
    span = (utcnow().date() - date.fromisoformat(min(picked))).days
    if span > 3660:
        raise ValueError("dates can go back ten years at most")
    loaded = await load_metrics(db, [metric, "vessels"], _only(picked), _TEN_MIN)
    series, vessels = loaded[metric], loaded["vessels"]
    returns, tags = await oil_returns(db, max(span, 0)), await get_tags(db)
    out = []
    for d in picked:
        pts = sorted(series.get(d, {}).items())
        ships = sorted(vessels.get(d, {}).items())
        out.append({"date": d, "return_pct": returns.get(d), "tag": tags.get(d), "partial": d == utcnow().date().isoformat(), "points": [list(p) for p in pts],
                    "vessels": [list(p) for p in ships], "mean": statistics.fmean(v for _, v in pts) if pts else None,
                    "mean_vessels": statistics.fmean(v for _, v in ships) if ships else None})
    return {"mode": "days", "metric": metric, **METRICS[metric], "days": out}
