"""Settings: config.yaml + environment overrides (TW_SECTION__KEY=value). Keys never logged."""
from __future__ import annotations

import copy
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("TW_CONFIG", ROOT / "config.yaml"))
EXAMPLE_PATH = ROOT / "config.example.yaml"

DEFAULTS: dict[str, Any] = {
    "app": {"host": "127.0.0.1", "port": 8765, "window_title": "TankerWatch", "open_browser": True,
            "data_dir": str(ROOT / "data"), "log_level": "INFO"},
    # data_mode: "simulation" (offline synthetic fleet) | "live" | "hybrid" (live where keys exist, sim fills gaps)
    "data_mode": "simulation",
    "budget": {"monthly_cap_usd": 150.0},
    "keys": {
        "aisstream": "", "aishub_username": "", "datalastic": "", "opensky_client_id": "", "opensky_client_secret": "",
        "eia": "", "alphavantage": "", "alpaca_key": "", "alpaca_secret": "", "anthropic": "",
    },
    "connectors": {
        "aisstream": {"enabled": True, "bounding_boxes": "world"},
        "aishub": {"enabled": False},
        "datalastic": {"enabled": False},
        "flights": {"enabled": True, "poll_seconds": 60, "sources": ["opensky", "adsblol"]},
        "prices": {"enabled": True, "poll_seconds": 300, "symbols": [
            "CL=F", "BZ=F", "USO", "BNO", "XOM", "CVX", "SHEL", "BP", "TTE", "COP", "OXY", "VLO", "MPC", "PSX",
            "FRO", "STNG", "DHT", "CMBT", "INSW", "TNK"]},
        "weather": {"enabled": True, "poll_seconds": 1800},
        "news": {"enabled": True, "poll_seconds": 900},
        "simulator": {"enabled": True, "fleet_size": 420, "aircraft": 300, "speed_factor": 60.0, "seed": 7},
        "ai_analyst": {"enabled": False, "model": "claude-opus-5-6", "max_notes_per_day": 30},
    },
    "cargo": {"bbl_per_tonne": 7.33, "seawater_density": 1.025, "ballast_draught_ratio": 0.42, "cargo_share_of_dwt": 0.97,
              "stale_draught_hours": 72},
    "signals": {"lookback_days": 60, "weights": {"supply_on_water": -0.35, "floating_storage": -0.25, "loadings": -0.2,
                                                   "discharges": 0.1, "jet_fuel": 0.1, "momentum": 0.2}},
    # Founders' trading rules (SPEC Addendum 3, docs/TRADING_RISK.md):
    #   instrument / tradable: cash oil funds only (USO = WTI, BNO = Brent). Futures (CL=F, BZ=F, MCL=F) are
    #     signal/reference symbols and are refused in every account (R1 never borrow, R2 long-only).
    #   max_gross_pct: whole-account ceiling, gross exposure <= this fraction of equity; hard-clamped to 1.0 (R3).
    #     max_notional_pct is the same ceiling per instrument (also clamped to 1.0; default 1.0 as Ryan asked).
    #   live_enabled + live_ack 'I UNDERSTAND' + a practice verdict of 'eligible' gate real money (R7).
    # autostart_paper: in data_mode simulation the paper bot starts with the app so trades appear on first run.
    # paper_accounts: named paper books, each opened at starting_cash ('bot' is the signal bot's; the others are
    # the founders' practice desks). Orders from the dashboard / for a non-bot account are always paper.
    "trading": {"broker": "paper", "instrument": "USO", "tradable": ["USO", "BNO"], "starting_cash": 100000.0,
                "max_gross_pct": 1.0, "max_notional_pct": 1.0,
                "daily_loss_limit_pct": 0.02, "max_drawdown_pct": 0.10, "live_enabled": False, "live_ack": "",
                # autostart_paper: start the strategy loop on boot when the broker is the paper broker (SPEC "Paper
                # Desk": in simulation mode paper trades appear on first run). Never auto-starts a live broker.
                "autostart_paper": True, "paper_accounts": ["bot", "jeffrey", "donald"],
                "alpaca_paper": True, "ibkr": {"host": "127.0.0.1", "port": 7497, "client_id": 7},
                # my_broker_app: the person's own broker app, shown first on the "Open in my broker" buttons
                # (trading/handoff.py BROKER_APPS ids, or "none"). Those buttons only open a web page.
                "my_broker_app": "none"},
    # ui: cosmetic preferences the Settings screen persists (also mirrored in localStorage by the front-end)
    "ui": {"crt": False, "large_text": False},
}

#: Top-level config sections the HTTP API may edit. ``app`` is deliberately restricted (see
#: ``APP_EDITABLE_KEYS``): data_dir/host/port decide where the database lives and which interfaces the
#: unauthenticated API binds to, so they are only ever changed by editing config.yaml by hand.
#: The only instruments any account may trade (SPEC Addendum 3 R2: cash oil funds, long-only). ``trading.tradable``
#: may narrow this list but never widen it: leveraged (UCO) or inverse (SCO) funds are leverage / shorting by proxy
#: (R1), so :func:`validate_shape` refuses them and ``trading.broker.normalise_tradable`` drops them at runtime.
TRADABLE_ALLOWED: tuple[str, ...] = ("USO", "BNO")

API_EDITABLE_SECTIONS: frozenset[str] = frozenset({"data_mode", "budget", "keys", "connectors", "cargo", "signals",
                                                   "trading", "ui", "app"})
APP_EDITABLE_KEYS: frozenset[str] = frozenset({"window_title", "open_browser", "log_level"})

_SECRET_QUERY_RE = re.compile(r"(?i)\b(api[_-]?key|apikey|token|access_token|secret|client_secret|password|passwd|key)"
                              r"=([^&\s'\"]+)")


def redact_secrets(text: Any, extra: "list[str] | None" = None) -> str:
    """Mask API keys that leaked into free text (URLs in exception messages, connector details, log lines).

    Two passes: ``?api_key=…``-style query parameters are replaced by ``api_key=***`` and every configured
    key value (``settings.data['keys']``, 6+ characters) is replaced by ``***`` wherever it appears.
    """
    s = str(text)
    if not s:
        return s
    s = _SECRET_QUERY_RE.sub(lambda m: f"{m.group(1)}=***", s)
    values: list[str] = list(extra or [])
    try:
        values += [str(v) for v in (settings.data.get("keys") or {}).values() if v]
    except Exception:  # noqa: BLE001 - settings may not exist yet during import
        pass
    for v in sorted({v for v in values if len(v) >= 6}, key=len, reverse=True):
        s = s.replace(v, "***")
    return s


def validate_shape(user: dict[str, Any]) -> None:
    """Raise ``ValueError`` when ``user`` (a merged user config) cannot be loaded by :class:`Settings`.

    Every top-level section whose DEFAULTS counterpart is a dict must be a dict (and vice versa), and the
    nested ``app``/``keys``/``connectors`` sections must keep the types reload()/key() rely on.
    """
    if not isinstance(user, dict):
        raise ValueError("config must be a mapping")
    for k, v in user.items():
        if k not in DEFAULTS:
            raise ValueError(f"unknown config section '{k}'")
        dv = DEFAULTS[k]
        if isinstance(dv, dict) and not isinstance(v, dict):
            raise ValueError(f"config section '{k}' must be a mapping, got {type(v).__name__}")
        if not isinstance(dv, dict) and isinstance(v, dict):
            raise ValueError(f"config value '{k}' must be a scalar, got a mapping")
        if isinstance(dv, dict) and isinstance(v, dict):
            for kk, vv in v.items():
                dvv = dv.get(kk)
                if isinstance(dvv, dict) and not isinstance(vv, dict):
                    raise ValueError(f"config value '{k}.{kk}' must be a mapping, got {type(vv).__name__}")
    app = user.get("app", {})
    if isinstance(app, dict) and "data_dir" in app and not isinstance(app["data_dir"], str):
        raise ValueError("app.data_dir must be a string")
    keys = user.get("keys", {})
    if isinstance(keys, dict) and any(isinstance(v, (dict, list)) for v in keys.values()):
        raise ValueError("keys.* must be strings")
    if "data_mode" in user and str(user["data_mode"]).lower() not in ("simulation", "live", "hybrid"):
        raise ValueError("data_mode must be simulation | live | hybrid")
    trading = user.get("trading", {})
    if isinstance(trading, dict) and "tradable" in trading:
        tradable = trading["tradable"]
        if isinstance(tradable, str):
            tradable = [tradable]
        if not isinstance(tradable, (list, tuple)) or any(not isinstance(v, str) for v in tradable):
            raise ValueError("trading.tradable must be a list of symbols")
        bad = sorted({v.strip().upper() for v in tradable} - set(TRADABLE_ALLOWED))
        if bad:
            raise ValueError(f"trading.tradable may only name {', '.join(TRADABLE_ALLOWED)} (R1/R2: cash oil funds, "
                             f"long-only, no leverage); rejected: {', '.join(bad)}")
    if isinstance(trading, dict) and "my_broker_app" in trading:
        from .trading.handoff import MY_BROKER_CHOICES   # local import: handoff imports TRADABLE_ALLOWED from here
        app_choice = trading["my_broker_app"]
        if not isinstance(app_choice, str) or app_choice.strip().lower() not in MY_BROKER_CHOICES:
            raise ValueError("trading.my_broker_app must be one of: " + ", ".join(MY_BROKER_CHOICES)
                             + " (pick 'none' if your broker is not listed)")


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _coerce(v: str) -> Any:
    """Env overrides arrive as strings; give them the type a YAML value would have."""
    s = v.strip()
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if low in ("", "null", "none", "~"):
        return ""
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    if s.startswith("[") or s.startswith("{"):
        try:
            return yaml.safe_load(s)
        except Exception:  # noqa: BLE001
            return s
    return s


def _apply_env(cfg: dict) -> dict:
    for k, v in os.environ.items():
        if not k.startswith("TW_"):
            continue
        path = k[3:].lower().split("__")
        node = cfg
        for p in path[:-1]:
            node = node.setdefault(p, {})
        # TW_KEYS__<NAME> is a secret: it must reach the connector exactly as typed. _coerce would turn a
        # digit-only key into an int (dropping leading zeros), '1234E567' into inf, 'on' into True and
        # 'null' into '' - silently, with the connector then failing as if the key were wrong.
        node[path[-1]] = v if path[0] == "keys" else _coerce(v)
    return cfg


class Settings:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self.data: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        user: dict = {}
        if self.path.exists():
            user = yaml.safe_load(self.path.read_text()) or {}
        self.data = _apply_env(_deep_merge(DEFAULTS, user))
        Path(self.data["app"]["data_dir"]).mkdir(parents=True, exist_ok=True)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for p in dotted.split("."):
            if not isinstance(node, dict) or p not in node:
                return default
            node = node[p]
        return node

    def key(self, name: str) -> str:
        return str(self.data.get("keys", {}).get(name, "") or "")

    def has_key(self, *names: str) -> bool:
        return all(bool(self.key(n)) for n in names)

    @property
    def data_mode(self) -> str:
        return str(self.data.get("data_mode", "simulation"))

    def save(self, update: dict[str, Any]) -> None:
        """Merge `update` into the user config file (not defaults) and reload.

        The merged document is validated (:func:`validate_shape`) and proven loadable by a throwaway
        ``Settings`` on a temp file *before* it replaces ``config.yaml`` atomically, so a malformed update
        can never leave a config file the app cannot start from. Raises ``ValueError`` on rejection.
        """
        user: dict = {}
        if self.path.exists():
            user = yaml.safe_load(self.path.read_text()) or {}
        if not isinstance(user, dict):
            user = {}
        merged = _deep_merge(user, update or {})
        validate_shape(merged)
        text = yaml.safe_dump(merged, sort_keys=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".yaml", dir=str(self.path.parent))
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(text)
            probe = Settings.__new__(Settings)
            probe.path = tmp
            probe.data = {}
            try:
                probe.reload()              # same code path as a fresh process start
            except Exception as e:  # noqa: BLE001
                raise ValueError(f"config would not load: {type(e).__name__}: {e}") from e
            os.replace(tmp, self.path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        self.reload()

    def filter_api_update(self, update: dict[str, Any]) -> dict[str, Any]:
        """Keep only the sections/keys the HTTP API is allowed to change (see ``API_EDITABLE_SECTIONS``)."""
        out: dict[str, Any] = {}
        for k, v in (update or {}).items():
            if k not in API_EDITABLE_SECTIONS:
                continue
            if k == "app":
                if isinstance(v, dict):
                    kept = {kk: vv for kk, vv in v.items() if kk in APP_EDITABLE_KEYS}
                    if kept:
                        out["app"] = kept
                continue
            out[k] = v
        return out

    def masked(self) -> dict[str, Any]:
        d = copy.deepcopy(self.data)
        d["keys"] = {k: ("•" * 8 + v[-4:] if v else "") for k, v in d.get("keys", {}).items()}
        return d


settings = Settings()
