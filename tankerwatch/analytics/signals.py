"""Daily oil-supply trading signal and walk-forward backtest.

Pipeline
--------
1. :func:`build_frame` / :func:`feature_frame` turn stored ``region_stats`` (GLOBAL + export/import regions),
   ``CL=F`` closes and aircraft counts into one daily feature frame. Every feature is a *trailing* transform
   (7-day change, 7d-vs-30d ratio, 10-day return, trailing z-score) so the frame can be sliced at any date
   without leaking the future.
2. :func:`signal_from_frame` z-scores each feature over the configured lookback, clamps to +/-3, blends with
   the configured weights and produces direction / strength / components / plain-English explanation.
3. :func:`compute_signal` runs that on the live database, stores the :class:`~tankerwatch.models.Signal` and
   publishes it on the bus under topic ``'signal'``.
4. :func:`backtest` / :func:`backtest_frame` walk forward day by day, computing the signal from data strictly
   before each day and holding a position proportional to its value during that day.

Sign convention: a positive composite is bullish for crude (long), negative is bearish (short). Supply-side
features (more oil on water, more floating storage, more loadings) carry negative weights by default.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Any, Iterable, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from ..bus import bus
from ..config import DEFAULTS, settings
from ..models import PricePoint, RegionStats, Signal, utcnow
from .jetfuel import daily_flights, rolling_zscore

try:  # regions.py is written by another implementer; degrade to "all regions" if it is missing or broken
    from .regions import EXPORT_REGIONS as _EXPORT_REGIONS, IMPORT_REGIONS as _IMPORT_REGIONS
except Exception:  # noqa: BLE001
    _EXPORT_REGIONS: set[str] = set()
    _IMPORT_REGIONS: set[str] = set()

log = logging.getLogger("tankerwatch.signals")

SIGNAL_NAME = "oil_supply_composite"
PRICE_SYMBOL = "CL=F"
GLOBAL_REGION = "GLOBAL"
FEATURES: tuple[str, ...] = ("supply_on_water", "floating_storage", "loadings", "discharges", "jet_fuel", "momentum")
UNDERLYING: tuple[str, ...] = ("laden_bbl", "floating_storage_bbl", "loadings_bbl_per_day", "discharges_bbl_per_day",
                               "flights", "close")
#: Extra frame columns that are *not* forward-filled: ``close_raw`` holds a close only on days that actually
#: had a market print, so the backtest evaluates real sessions, never manufactured weekend closes.
EXTRA_COLUMNS: tuple[str, ...] = ("close_raw",)
#: Days of underlying history loaded in front of the requested window for the trailing transforms.
HISTORY_MARGIN_DAYS = 45
DEFAULT_WEIGHTS: dict[str, float] = dict(DEFAULTS["signals"]["weights"])
DEFAULT_LOOKBACK_DAYS: int = int(DEFAULTS["signals"]["lookback_days"])

LONG_THRESHOLD = 0.25
SHORT_THRESHOLD = -0.25
ZSCORE_CLAMP = 3.0
MIN_HISTORY_DAYS = 10          # fewer days of history than this -> flat signal
MIN_FEATURE_OBS = 5            # fewer non-null observations in the lookback window -> feature ignored
CHANGE_WINDOW = 7              # days, for supply-on-water / floating storage change
FLOW_SHORT, FLOW_LONG = 7, 30  # days, loadings/discharges short vs long mean
MOMENTUM_WINDOW = 10           # days, CL=F return
JET_WINDOW = 30                # days, flights z-score window
FFILL_LIMIT = 5                # days a stale underlying series may be carried forward

# 1 tick slippage ($0.01/bbl = $10/contract) + $2.50 commission on a ~$70k CL contract ~= 0.02% per unit of turnover
COST_PER_TRADE = 0.0002
TRADING_DAYS_PER_YEAR = 252

FEATURE_LABELS: dict[str, str] = {
    "supply_on_water": "Laden crude at sea",
    "floating_storage": "Floating storage",
    "loadings": "Export-region loadings",
    "discharges": "Import-region discharges",
    "jet_fuel": "Flight activity (jet fuel proxy)",
    "momentum": "WTI price momentum",
}


# --------------------------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------------------------
def _finite(x: Any, default: float = 0.0) -> float:
    """Coerce to a finite float (NaN/inf/None -> ``default``)."""
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _day(ts: datetime | pd.Timestamp) -> pd.Timestamp:
    t = pd.Timestamp(ts)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return t.normalize()


def _weights() -> dict[str, float]:
    w = settings.get("signals.weights") or {}
    out = dict(DEFAULT_WEIGHTS)
    for k, v in dict(w).items():
        out[str(k)] = _finite(v)
    return out


def _lookback() -> int:
    return max(MIN_HISTORY_DAYS, int(_finite(settings.get("signals.lookback_days"), DEFAULT_LOOKBACK_DAYS)))


def _pick_global(regions: Iterable[str]) -> Optional[str]:
    names = list(dict.fromkeys(regions))
    for n in names:
        if n == GLOBAL_REGION:
            return n
    for n in names:
        if n.strip().lower() in {"global", "world", "all"}:
            return n
    return None


def _daily_last(df: pd.DataFrame, col: str) -> pd.Series:
    """Last observation per UTC day for a stock-type series (e.g. barrels at sea)."""
    if df.empty:
        return pd.Series(dtype=float, name=col)
    s = df.set_index("day")[col].astype(float)
    s = s.groupby(level=0).last()
    s.name = col
    return s


def _daily_flow_sum(df: pd.DataFrame, col: str, regions: set[str]) -> pd.Series:
    """Per-day mean of a flow-type series within each region, summed across the selected regions."""
    if df.empty:
        return pd.Series(dtype=float, name=col)
    sub = df[df["region"].isin(regions)] if regions else df
    if sub.empty:
        return pd.Series(dtype=float, name=col)
    per_region = sub.groupby(["day", "region"])[col].mean()
    s = per_region.groupby(level=0).sum().astype(float)
    s.name = col
    return s


def _pct_change(s: pd.Series, periods: int) -> pd.Series:
    """Trailing percent change (in %) that never divides by zero."""
    prev = s.shift(periods)
    out = (s - prev) / prev.where(prev.abs() > 1e-9) * 100.0
    return out.replace([np.inf, -np.inf], np.nan)


def _log_change(s: pd.Series, periods: int) -> pd.Series:
    """Trailing change of a non-negative *stock* series in log points (x100), ``100·(log1p(s) − log1p(s[t−p]))``.

    For large levels this is the ordinary percent change; unlike a ratio to the previous value it is defined
    and *symmetric* when the base is zero: a build from 0 to X prints the same magnitude (opposite sign) as
    a draw from X to 0, so floating storage that is exactly 0 bbl for weeks (fresh install, quiet market)
    cannot produce a one-sided -100 % print that flips the composite on its own.
    """
    cur = np.log1p(s.clip(lower=0.0))
    prev = cur.shift(periods)
    out = (cur - prev) * 100.0
    return out.replace([np.inf, -np.inf], np.nan)


# --------------------------------------------------------------------------------------------------------------
# feature frame
# --------------------------------------------------------------------------------------------------------------
def build_frame(region_stats: Sequence[RegionStats], prices: Sequence[PricePoint],
                flight_history: Sequence[tuple[datetime, int]],
                export_regions: Optional[set[str]] = None, import_regions: Optional[set[str]] = None) -> pd.DataFrame:
    """Build the daily feature frame from in-memory rows (pure; used by :func:`feature_frame` and tests).

    Index: tz-aware UTC midnight ``DatetimeIndex`` named ``date`` covering every day with any data.
    Columns: the six raw underlying series (``laden_bbl``, ``floating_storage_bbl``, ``loadings_bbl_per_day``,
    ``discharges_bbl_per_day``, ``flights``, ``close``) plus the six features in :data:`FEATURES`:

    * ``supply_on_water``  - 7-day % change of GLOBAL laden barrels at sea
    * ``floating_storage`` - 7-day % change of GLOBAL floating-storage barrels
    * ``loadings``         - export-region loadings, 7-day mean vs 30-day mean (%)
    * ``discharges``       - import-region discharges, 7-day mean vs 30-day mean (%)
    * ``jet_fuel``         - trailing 30-day z-score of daily mean flights in view
    * ``momentum``         - 10-day % return of CL=F closes

    All transforms are trailing, so ``frame.loc[frame.index < t]`` is exactly what was knowable before ``t``.
    """
    export_regions = set(export_regions) if export_regions is not None else set(_EXPORT_REGIONS)
    import_regions = set(import_regions) if import_regions is not None else set(_IMPORT_REGIONS)

    rs = pd.DataFrame([r.model_dump() for r in region_stats]) if region_stats else pd.DataFrame(
        columns=["region", "ts", "laden_bbl", "floating_storage_bbl", "loadings_bbl_per_day", "discharges_bbl_per_day"])
    if not rs.empty:
        rs["day"] = pd.to_datetime(rs["ts"], utc=True).dt.normalize()
        rs["region"] = rs["region"].astype(str)
        present = set(rs["region"].unique())
        glob = _pick_global(present)
        others = present - ({glob} if glob else set())
        exp = export_regions & others or others
        imp = import_regions & others or others
        g = rs[rs["region"] == glob] if glob else pd.DataFrame(columns=rs.columns)
        if glob is None and not rs.empty:
            # No GLOBAL row: aggregate stocks across all regions per day instead.
            g = rs.groupby(["day", "region"]).last().groupby(level=0).sum(numeric_only=True).reset_index()
            g["region"] = GLOBAL_REGION
        laden = _daily_last(g, "laden_bbl")
        storage = _daily_last(g, "floating_storage_bbl")
        loadings = _daily_flow_sum(rs[rs["region"] != glob] if glob else rs, "loadings_bbl_per_day", exp)
        discharges = _daily_flow_sum(rs[rs["region"] != glob] if glob else rs, "discharges_bbl_per_day", imp)
    else:
        laden = storage = loadings = discharges = pd.Series(dtype=float)

    if prices:
        px = pd.DataFrame([{"day": _day(p.ts), "close": float(p.close)} for p in prices if p.close is not None])
        close = px.groupby("day")["close"].last() if not px.empty else pd.Series(dtype=float)
    else:
        close = pd.Series(dtype=float)
    flights = daily_flights(flight_history)

    parts = {"laden_bbl": laden, "floating_storage_bbl": storage, "loadings_bbl_per_day": loadings,
             "discharges_bbl_per_day": discharges, "flights": flights, "close": close}
    frame = pd.DataFrame({k: v.astype(float) for k, v in parts.items()})
    if frame.empty:
        frame = pd.DataFrame(columns=list(UNDERLYING) + list(FEATURES), index=pd.DatetimeIndex([], tz="UTC", name="date"))
        return frame.astype(float)

    full_idx = pd.date_range(frame.index.min(), frame.index.max(), freq="D", tz="UTC", name="date")
    frame = frame.reindex(full_idx).sort_index()
    frame["close_raw"] = frame["close"]          # real sessions only (no ffill) for the backtest
    for col in UNDERLYING:
        frame[col] = frame[col].ffill(limit=FFILL_LIMIT)

    frame["supply_on_water"] = _log_change(frame["laden_bbl"], CHANGE_WINDOW)
    frame["floating_storage"] = _log_change(frame["floating_storage_bbl"], CHANGE_WINDOW)
    for feat, col in (("loadings", "loadings_bbl_per_day"), ("discharges", "discharges_bbl_per_day")):
        short = frame[col].rolling(FLOW_SHORT, min_periods=3).mean()
        long = frame[col].rolling(FLOW_LONG, min_periods=FLOW_SHORT).mean()
        frame[feat] = ((short / long.where(long.abs() > 1e-9)) - 1.0) * 100.0
        frame[feat] = frame[feat].replace([np.inf, -np.inf], np.nan)
    frame["jet_fuel"] = rolling_zscore(frame["flights"], JET_WINDOW)
    frame["momentum"] = _pct_change(frame["close"], MOMENTUM_WINDOW)
    frame.index.name = "date"
    return frame[list(UNDERLYING) + list(EXTRA_COLUMNS) + list(FEATURES)].astype(float)


async def feature_frame(db, days: Optional[int] = None) -> pd.DataFrame:
    """Daily feature frame from the database (see :func:`build_frame`). ``days`` trims to the most recent rows
    *after* all trailing transforms are computed, so the returned window is complete.

    Reads are bounded by *time*, not row count: region statistics since ``days + HISTORY_MARGIN_DAYS`` days ago
    (the simulator writes ~70 rows per simulated day, a live scheduler 18 rows every 10 minutes) and one close
    per UTC day aggregated in SQL, so a growing table of intraday price rows can never crowd out the daily
    history the lookback and the backtest depend on.
    """
    span_days = int(days) + HISTORY_MARGIN_DAYS if days is not None and days > 0 else 400
    # Windows end at the newest *stored* row (not the wall clock) so the frame is right under the simulated
    # clock and when a feed has been down for a while.
    newest_rs = await db.region_stats(limit=1)
    rs_end = newest_rs[-1].ts if newest_rs else utcnow()
    try:
        region_stats = await db.region_stats(limit=500_000, since=rs_end - pd.Timedelta(days=span_days))
    except TypeError:  # older Database without the ``since`` parameter
        region_stats = await db.region_stats(limit=500_000)
    daily = getattr(db, "daily_closes", None)
    if daily is not None:
        last_px = await db.latest_price(PRICE_SYMBOL)
        prices = await daily(PRICE_SYMBOL, days=span_days, end=last_px.ts if last_px else utcnow())
    else:
        prices = await db.prices(PRICE_SYMBOL, limit=5000)
    flights = await db.aircraft_count_history()
    frame = build_frame(region_stats, prices, flights)
    if days is not None and days > 0:
        frame = frame.tail(int(days))
    return frame


# --------------------------------------------------------------------------------------------------------------
# signal
# --------------------------------------------------------------------------------------------------------------
def _describe(feature: str, raw: float, contribution: float) -> str:
    """One plain-English sentence for a feature's current reading and its tilt."""
    tilt = "bearish" if contribution < 0 else "bullish"
    if feature == "supply_on_water":
        return f"Laden crude at sea {'rose' if raw >= 0 else 'fell'} {abs(raw):.1f}% over {CHANGE_WINDOW} days ({tilt})."
    if feature == "floating_storage":
        return f"Floating storage {'rose' if raw >= 0 else 'fell'} {abs(raw):.1f}% over {CHANGE_WINDOW} days ({tilt})."
    if feature == "loadings":
        return (f"Export-region loadings are running {abs(raw):.1f}% {'above' if raw >= 0 else 'below'} "
                f"their {FLOW_LONG}-day average ({tilt}).")
    if feature == "discharges":
        return (f"Import-region discharges are running {abs(raw):.1f}% {'above' if raw >= 0 else 'below'} "
                f"their {FLOW_LONG}-day average ({tilt}).")
    if feature == "jet_fuel":
        return (f"Flight activity is {abs(raw):.1f} sigma {'above' if raw >= 0 else 'below'} its {JET_WINDOW}-day norm, "
                f"a {'firmer' if raw >= 0 else 'softer'} jet fuel demand proxy ({tilt}).")
    if feature == "momentum":
        return f"WTI {'gained' if raw >= 0 else 'lost'} {abs(raw):.1f}% over {MOMENTUM_WINDOW} days ({tilt} trend)."
    return f"{FEATURE_LABELS.get(feature, feature)} reads {raw:.2f} ({tilt})."


def _direction(value: float) -> str:
    if value > LONG_THRESHOLD:
        return "long"
    if value < SHORT_THRESHOLD:
        return "short"
    return "flat"


def signal_from_frame(frame: pd.DataFrame, weights: Optional[Mapping[str, float]] = None,
                      lookback_days: int = DEFAULT_LOOKBACK_DAYS, min_days: int = MIN_HISTORY_DAYS) -> dict[str, Any]:
    """Pure signal computation on a feature frame (every row of ``frame`` is treated as known history).

    Each feature's latest reading is z-scored against the trailing ``lookback_days`` rows (population std),
    clamped to +/-3 and multiplied by its weight; the sum is the composite ``value``. Returns a dict with keys
    ``value, zscore, direction, strength, components, explanation, n_days, as_of``. Features without enough
    observations contribute 0 and are flagged ``insufficient`` in ``components``.
    """
    w = dict(DEFAULT_WEIGHTS)
    w.update({k: _finite(v) for k, v in (weights or {}).items()})
    n_days = int(len(frame.index))
    as_of = frame.index[-1].isoformat() if n_days else None
    components: dict[str, Any] = {}

    if n_days < min_days:
        for f in FEATURES:
            components[f] = {"raw": None, "zscore": 0.0, "weight": w.get(f, 0.0), "contribution": 0.0,
                             "label": FEATURE_LABELS[f], "status": "insufficient"}
        components["_meta"] = {"n_days": n_days, "lookback_days": int(lookback_days), "as_of": as_of,
                               "min_days": int(min_days)}
        return {"value": 0.0, "zscore": 0.0, "direction": "flat", "strength": 0.0, "components": components,
                "explanation": (f"Insufficient history: only {n_days} day(s) of data, at least {min_days} are needed "
                                f"before a signal is issued. Staying flat."),
                "n_days": n_days, "as_of": as_of}

    window = frame.tail(int(lookback_days))
    value = 0.0
    for f in FEATURES:
        weight = _finite(w.get(f, 0.0))
        series = window[f].dropna() if f in window.columns else pd.Series(dtype=float)
        if len(series) < MIN_FEATURE_OBS:
            components[f] = {"raw": _finite(series.iloc[-1]) if len(series) else None, "zscore": 0.0, "weight": weight,
                             "contribution": 0.0, "label": FEATURE_LABELS[f], "status": "insufficient"}
            continue
        raw = float(series.iloc[-1])
        std = float(series.std(ddof=0))
        z = 0.0 if std < 1e-12 else (raw - float(series.mean())) / std
        z = _clamp(_finite(z), -ZSCORE_CLAMP, ZSCORE_CLAMP)
        contribution = weight * z
        value += contribution
        components[f] = {"raw": raw, "zscore": z, "weight": weight, "contribution": contribution,
                         "label": FEATURE_LABELS[f], "status": "ok", "n_obs": int(len(series))}

    value = _finite(value)
    direction = _direction(value)
    strength = _clamp(abs(value) / 2.0, 0.0, 1.0)
    components["_meta"] = {"n_days": n_days, "lookback_days": int(lookback_days), "as_of": as_of,
                           "min_days": int(min_days)}

    usable = [f for f in FEATURES if components[f]["status"] == "ok"]
    if not usable:
        explanation = (f"{n_days} days of history but no feature has enough observations yet "
                       f"(need {MIN_FEATURE_OBS} each). Staying flat.")
        return {"value": 0.0, "zscore": 0.0, "direction": "flat", "strength": 0.0, "components": components,
                "explanation": explanation, "n_days": n_days, "as_of": as_of}

    drivers = sorted(usable, key=lambda f: abs(components[f]["contribution"]), reverse=True)
    drivers = [f for f in drivers if abs(components[f]["contribution"]) > 1e-9][:2]
    verdict = {"long": "bullish for crude", "short": "bearish for crude", "flat": "neutral"}[direction]
    sentences = [f"Composite oil-supply score {value:+.2f} is {verdict} ({direction}, strength {strength:.0%})."]
    if drivers:
        sentences += [_describe(f, components[f]["raw"], components[f]["contribution"]) for f in drivers]
    else:
        sentences.append("All features are close to their recent averages, so no single driver stands out.")
    return {"value": value, "zscore": value, "direction": direction, "strength": strength, "components": components,
            "explanation": " ".join(sentences), "n_days": n_days, "as_of": as_of}


async def compute_signal(db, now: Optional[datetime] = None) -> Signal:
    """Compute today's ``oil_supply_composite`` signal from the database, store it and publish on ``'signal'``.

    ``now`` stamps the signal (default ``utcnow()``, the simulated/replay clock). The replay engine passes its
    hold clock so the row sits exactly at the hold point and never a few milliseconds ahead of the capped reads.
    """
    lookback = _lookback()
    frame = await feature_frame(db, days=lookback + FLOW_LONG + 15)
    res = signal_from_frame(frame, _weights(), lookback_days=lookback)
    sig = Signal(ts=now or utcnow(), name=SIGNAL_NAME, value=res["value"], zscore=res["zscore"],
                 direction=res["direction"], strength=res["strength"], components=res["components"],
                 explanation=res["explanation"])
    await db.add_signal(sig)
    await bus.publish("signal", sig)
    log.info("signal %s value=%+.3f direction=%s strength=%.2f", sig.name, sig.value, sig.direction, sig.strength)
    return sig


# --------------------------------------------------------------------------------------------------------------
# backtest
# --------------------------------------------------------------------------------------------------------------
def backtest_frame(frame: pd.DataFrame, weights: Optional[Mapping[str, float]] = None,
                   lookback_days: int = DEFAULT_LOOKBACK_DAYS, days: int = 60,
                   cost_per_trade: float = COST_PER_TRADE, starting_cash: float = 100_000.0,
                   min_days: int = MIN_HISTORY_DAYS) -> dict[str, Any]:
    """Walk-forward backtest on a feature frame (pure).

    For each of the last ``days`` trading days ``t`` with a CL=F close: the signal is computed from
    ``frame.loc[frame.index < t]`` only, the position held through ``t`` is ``clamp(value, -1, 1)`` (fraction of
    one fully invested unit), PnL is ``position * (close_t / close_{t-1} - 1)`` and every unit of turnover
    costs ``cost_per_trade`` (0.02% ~ 1 tick slippage + $2.50/contract commission).
    """
    w = dict(DEFAULT_WEIGHTS)
    w.update({k: _finite(v) for k, v in (weights or {}).items()})
    params = {"weights": w, "lookback_days": int(lookback_days), "days_requested": int(days),
              "cost_per_trade": cost_per_trade, "starting_cash": starting_cash, "symbol": PRICE_SYMBOL,
              "slippage": "1 tick", "commission_usd_per_contract": 2.5, "position_rule": "clamp(value, -1, 1) next day"}
    empty = {"equity_curve": [], "returns": [], "signals": [], "positions": [], "sharpe": 0.0, "max_drawdown": 0.0,
             "hit_rate": 0.0, "trades": 0, "exposure": 0.0, "total_return": 0.0, "final_equity": starting_cash,
             "params": params, "days": 0}
    if frame.empty or "close" not in frame.columns:
        return empty
    # Evaluate on real sessions only: ``close_raw`` is never forward-filled, so weekends/holidays carry no
    # phantom return, no turnover cost and do not count as trading days (Sharpe is annualised with 252).
    close_col = "close_raw" if "close_raw" in frame.columns else "close"
    closes = frame[close_col].dropna()
    if len(closes) < 2:
        return empty

    eval_idx = closes.index[-int(days):] if days and days > 0 else closes.index
    eval_idx = eval_idx[eval_idx != closes.index[0]]  # first close has no prior close
    if len(eval_idx) == 0:
        return empty

    equity = float(starting_cash)
    first_prev = closes.index[closes.index.get_loc(eval_idx[0]) - 1]
    equity_curve: list[list[Any]] = [[first_prev.isoformat(), equity]]
    returns: list[float] = []
    signals: list[list[Any]] = []
    positions: list[list[Any]] = []
    pos_prev = 0.0
    trades = 0
    wins = active = 0
    peak = equity
    max_dd = 0.0

    for t in eval_idx:
        i = closes.index.get_loc(t)
        hist = frame.loc[frame.index < t]           # strictly before t: no look-ahead
        sig = signal_from_frame(hist, w, lookback_days=lookback_days, min_days=min_days)
        pos = _clamp(_finite(sig["value"]), -1.0, 1.0)
        ret = _finite(closes.iloc[i] / closes.iloc[i - 1] - 1.0)
        turnover = abs(pos - pos_prev)
        if turnover > 1e-9:
            trades += 1
        r = pos * ret - turnover * cost_per_trade
        equity *= (1.0 + r)
        peak = max(peak, equity)
        max_dd = max(max_dd, 1.0 - equity / peak if peak > 0 else 0.0)
        if abs(pos) > 1e-9:
            active += 1
            if r > 0:
                wins += 1
        returns.append(r)
        signals.append([t.isoformat(), _finite(sig["value"])])
        positions.append([t.isoformat(), pos])
        equity_curve.append([t.isoformat(), equity])
        pos_prev = pos

    arr = np.asarray(returns, dtype=float)
    std = float(arr.std(ddof=1)) if len(arr) > 1 else 0.0
    sharpe = float(arr.mean() / std * math.sqrt(TRADING_DAYS_PER_YEAR)) if std > 1e-12 else 0.0
    exposure = float(np.mean([abs(p[1]) for p in positions])) if positions else 0.0
    return {
        "equity_curve": equity_curve,
        "returns": [_finite(x) for x in returns],
        "signals": signals,
        "positions": positions,
        "sharpe": _finite(sharpe),
        "max_drawdown": _finite(max_dd),
        "hit_rate": _finite(wins / active) if active else 0.0,
        "trades": int(trades),
        "exposure": _finite(exposure),
        "total_return": _finite(equity / starting_cash - 1.0),
        "final_equity": _finite(equity, starting_cash),
        "params": params,
        "days": int(len(returns)),
    }


async def backtest(db, days: int = 60) -> dict[str, Any]:
    """Walk-forward backtest over the last ``days`` trading days of stored history (see :func:`backtest_frame`).

    Loads enough extra history before the evaluation window for the lookback and the 30-day flow windows.
    """
    lookback = _lookback()
    frame = await feature_frame(db, days=int(days) + lookback + FLOW_LONG + 15)
    starting_cash = _finite(settings.get("trading.starting_cash"), 100_000.0) or 100_000.0
    return backtest_frame(frame, _weights(), lookback_days=lookback, days=int(days), starting_cash=starting_cash)


__all__ = ["SIGNAL_NAME", "FEATURES", "UNDERLYING", "EXTRA_COLUMNS", "DEFAULT_WEIGHTS", "build_frame", "feature_frame",
           "signal_from_frame", "compute_signal", "backtest_frame", "backtest"]
