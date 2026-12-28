"""Jet fuel demand proxy derived from aircraft counts.

The flights connector periodically records how many aircraft were "in view" (``db.record_aircraft_count``).
Averaged per UTC day this is a crude but timely proxy for jet fuel demand: more flights in the air means more
kerosene burned, which (at the margin) is supportive for crude.

Everything here is pure pandas except :func:`jet_fuel_proxy`, which reads the history from the database.
All statistics are trailing (no look-ahead) so the same functions can be reused inside the backtest.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

WINDOW_DAYS = 30
MIN_PERIODS = 5


def daily_flights(history: Iterable[tuple[datetime, int]]) -> pd.Series:
    """Collapse raw ``(timestamp, count)`` samples into mean flights-in-view per UTC day.

    Returns a float Series indexed by tz-aware UTC midnight timestamps, sorted ascending, named ``flights``.
    An empty history yields an empty Series.
    """
    rows = [(ts, n) for ts, n in history if ts is not None and n is not None]
    if not rows:
        return pd.Series(dtype=float, name="flights")
    idx = pd.to_datetime([ts for ts, _ in rows], utc=True)
    s = pd.Series([float(n) for _, n in rows], index=idx).sort_index()
    daily = s.groupby(s.index.normalize()).mean()
    daily.name = "flights"
    daily.index.name = "date"
    return daily


def rolling_zscore(series: pd.Series, window: int = WINDOW_DAYS, min_periods: int = MIN_PERIODS) -> pd.Series:
    """Trailing z-score of every point against the ``window`` observations ending at that point (inclusive).

    Uses population std (ddof=0). Where the window is too short or has zero variance the z-score is NaN, so
    callers can decide how to treat "no information" rather than receiving a spurious number.
    """
    if series.empty:
        return series.astype(float)
    mean = series.rolling(window, min_periods=min_periods).mean()
    std = series.rolling(window, min_periods=min_periods).std(ddof=0)
    std = std.where(std > 1e-12)
    z = (series - mean) / std
    return z.replace([np.inf, -np.inf], np.nan)


def zscore_last(series: pd.Series, window: int = WINDOW_DAYS, min_periods: int = MIN_PERIODS) -> float:
    """Z-score of the most recent point; 0.0 when undefined (too little history or flat series)."""
    z = rolling_zscore(series, window, min_periods)
    if z.empty:
        return 0.0
    last = z.iloc[-1]
    return float(last) if np.isfinite(last) else 0.0


def proxy_from_history(history: Sequence[tuple[datetime, int]], window_days: int = WINDOW_DAYS) -> dict[str, Any]:
    """Pure version of :func:`jet_fuel_proxy` operating on an in-memory ``(ts, count)`` history."""
    daily = daily_flights(history)
    value = float(daily.iloc[-1]) if len(daily) else 0.0
    z = zscore_last(daily, window_days)
    latest_sample = max(history, key=lambda r: r[0]) if history else None
    flights = int(latest_sample[1]) if latest_sample else 0
    return {
        "value": value,
        "zscore": z,
        "flights": flights,
        "history": [[ts.isoformat(), round(float(n), 2)] for ts, n in daily.items()],
        "days": int(len(daily)),
        "window_days": int(window_days),
    }


async def jet_fuel_proxy(db, window_days: int = WINDOW_DAYS) -> dict[str, Any]:
    """Jet fuel demand proxy from stored aircraft counts.

    Returns ``{value, zscore, flights, history, days, window_days}`` where ``value`` is today's mean
    flights-in-view, ``zscore`` compares it with the trailing ``window_days`` daily means, ``flights`` is the
    most recent raw sample and ``history`` is ``[[iso_day, mean_flights], ...]`` for charting.
    """
    history = await db.aircraft_count_history()
    return proxy_from_history(history, window_days)
