"""SQLite persistence (aiosqlite). One Database instance shared via `get_db()`."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import aiosqlite

from .config import settings
from .models import (Aircraft, CargoEstimate, Fill, Order, Position, PricePoint, RegionStats, Signal,
                     VesselStatic, utcnow)

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS vessels (
  mmsi INTEGER PRIMARY KEY, imo INTEGER, name TEXT, ship_type INTEGER, length_m REAL, beam_m REAL,
  design_draught_m REAL, dwt_t REAL, vessel_class TEXT, destination TEXT, eta TEXT, flag TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS positions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, mmsi INTEGER, ts TEXT, lat REAL, lon REAL, sog_kn REAL, cog_deg REAL,
  heading_deg REAL, nav_status INTEGER, draught_m REAL, source TEXT);
CREATE INDEX IF NOT EXISTS ix_positions_mmsi_ts ON positions(mmsi, ts);
CREATE INDEX IF NOT EXISTS ix_positions_ts ON positions(ts);
CREATE TABLE IF NOT EXISTS cargo (
  id INTEGER PRIMARY KEY AUTOINCREMENT, mmsi INTEGER, ts TEXT, draught_m REAL, sog_kn REAL, laden_fraction REAL,
  cargo_tonnes REAL, cargo_bbl REAL, method TEXT, confidence REAL, state TEXT);
CREATE INDEX IF NOT EXISTS ix_cargo_mmsi_ts ON cargo(mmsi, ts);
CREATE TABLE IF NOT EXISTS aircraft (
  icao24 TEXT PRIMARY KEY, callsign TEXT, ts TEXT, lat REAL, lon REAL, alt_m REAL, velocity_ms REAL,
  heading_deg REAL, on_ground INTEGER, source TEXT);
CREATE TABLE IF NOT EXISTS prices (
  symbol TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, source TEXT,
  PRIMARY KEY(symbol, ts));
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, name TEXT, value REAL, zscore REAL, direction TEXT, strength REAL,
  components TEXT, explanation TEXT);
CREATE INDEX IF NOT EXISTS ix_signals_name_ts ON signals(name, ts);
CREATE TABLE IF NOT EXISTS region_stats (
  region TEXT, ts TEXT, vessels INTEGER, laden_vessels INTEGER, laden_tonnes REAL, laden_bbl REAL,
  floating_storage_bbl REAL, loadings_bbl_per_day REAL, discharges_bbl_per_day REAL, avg_laden_speed_kn REAL,
  PRIMARY KEY(region, ts));
CREATE INDEX IF NOT EXISTS ix_region_stats_ts ON region_stats(ts);
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY, ts TEXT, symbol TEXT, side TEXT, qty REAL, type TEXT, limit_price REAL, status TEXT,
  broker TEXT, note TEXT, account TEXT NOT NULL DEFAULT 'bot');
CREATE TABLE IF NOT EXISTS fills (
  id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, ts TEXT, symbol TEXT, side TEXT, qty REAL, price REAL, commission REAL,
  account TEXT NOT NULL DEFAULT 'bot');
CREATE TABLE IF NOT EXISTS equity_curve (
  account TEXT NOT NULL DEFAULT 'bot', ts TEXT, equity REAL, cash REAL, PRIMARY KEY(account, ts));
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""

#: Paper account every trading row belongs to unless told otherwise (the signal bot's book).
DEFAULT_ACCOUNT = "bot"

#: Columns added after the first release: (table, column, DDL type). Applied idempotently in ``connect()``
#: so an existing database upgrades in place (SQLite has no ``ADD COLUMN IF NOT EXISTS``).
MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("vessels", "specs_filled", "TEXT"),
)

#: Price rows whose ``source`` ends with one of these are intraday ticks/bars (pruned after a few days).
INTRADAY_SOURCE_SUFFIXES: tuple[str, ...] = (":5m", ":1m", ":15m", ":tick")


def _iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _dt(s: str | None) -> datetime | None:
    if not s:
        return None
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


class Database:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or Path(settings.get("app.data_dir")) / "tankerwatch.sqlite")
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> "Database":
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = await aiosqlite.connect(self.path)
            self._conn.row_factory = aiosqlite.Row
            await self._conn.executescript(SCHEMA)
            await self._conn.commit()
            await self._migrate()
        return self

    async def _columns(self, table: str) -> list[dict[str, Any]]:
        cur = await self.conn.execute(f"PRAGMA table_info({table})")
        return [dict(r) for r in await cur.fetchall()]

    async def _migrate(self) -> None:
        """Bring a database created by an older build up to the current schema.

        * generic ``MIGRATIONS`` add missing columns (SQLite has no ``ADD COLUMN IF NOT EXISTS``).
        * ``orders`` / ``fills`` gain ``account TEXT NOT NULL DEFAULT 'bot'`` (existing rows become the bot's).
        * ``equity_curve`` used to be keyed by ``ts`` alone; it is recreated with ``PRIMARY KEY(account, ts)``
          and the old rows are copied over as account ``'bot'``.
        """
        for table, column, ddl in MIGRATIONS:
            cols = {c["name"] for c in await self._columns(table)}
            if column not in cols:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        for table in ("orders", "fills"):
            cols = {c["name"] for c in await self._columns(table)}
            if "account" not in cols:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN account TEXT NOT NULL DEFAULT '{DEFAULT_ACCOUNT}'")
        eq = await self._columns("equity_curve")
        names = {c["name"] for c in eq}
        pk = {c["name"] for c in eq if c["pk"]}
        if "account" not in names or pk != {"account", "ts"}:
            await self.conn.execute("DROP TABLE IF EXISTS equity_curve_new")
            await self.conn.execute(
                "CREATE TABLE equity_curve_new (account TEXT NOT NULL DEFAULT 'bot', ts TEXT, equity REAL, cash REAL, "
                "PRIMARY KEY(account, ts))")
            acct_expr = "account" if "account" in names else f"'{DEFAULT_ACCOUNT}'"
            await self.conn.execute(
                f"INSERT OR REPLACE INTO equity_curve_new (account, ts, equity, cash) "
                f"SELECT {acct_expr}, ts, equity, cash FROM equity_curve")
            await self.conn.execute("DROP TABLE equity_curve")
            await self.conn.execute("ALTER TABLE equity_curve_new RENAME TO equity_curve")
        await self.conn.commit()

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "Database not connected; call await db.connect()"
        return self._conn

    # ---- vessels ----
    _UPSERT_VESSEL_SQL = """INSERT INTO vessels (mmsi,imo,name,ship_type,length_m,beam_m,design_draught_m,dwt_t,vessel_class,
                                                 destination,eta,flag,updated_at,specs_filled)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(mmsi) DO UPDATE SET imo=COALESCE(excluded.imo,imo), name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE name END,
               ship_type=COALESCE(excluded.ship_type,ship_type), length_m=COALESCE(excluded.length_m,length_m),
               beam_m=COALESCE(excluded.beam_m,beam_m), design_draught_m=COALESCE(excluded.design_draught_m,design_draught_m),
               dwt_t=COALESCE(excluded.dwt_t,dwt_t), vessel_class=excluded.vessel_class, destination=COALESCE(excluded.destination,destination),
               eta=COALESCE(excluded.eta,eta), flag=COALESCE(excluded.flag,flag), updated_at=excluded.updated_at,
               specs_filled=excluded.specs_filled"""

    @staticmethod
    def _vessel_params(v: VesselStatic) -> tuple:
        filled = ",".join(getattr(v, "specs_filled", None) or [])
        return (v.mmsi, v.imo, v.name, v.ship_type, v.length_m, v.beam_m, v.design_draught_m, v.dwt_t,
                v.vessel_class.value, v.destination, v.eta, v.flag, _iso(v.updated_at), filled)

    async def upsert_vessel(self, v: VesselStatic) -> None:
        await self.conn.execute(self._UPSERT_VESSEL_SQL, self._vessel_params(v))
        await self.conn.commit()

    async def upsert_vessels(self, rows: Iterable[VesselStatic]) -> int:
        """Batched upsert: one executemany + one commit instead of one fsync per vessel."""
        params = [self._vessel_params(v) for v in rows]
        if not params:
            return 0
        await self.conn.executemany(self._UPSERT_VESSEL_SQL, params)
        await self.conn.commit()
        return len(params)

    async def get_vessel(self, mmsi: int) -> VesselStatic | None:
        cur = await self.conn.execute("SELECT * FROM vessels WHERE mmsi=?", (mmsi,))
        r = await cur.fetchone()
        return self._row_vessel(r) if r else None

    async def list_vessels(self, limit: int = 5000) -> list[VesselStatic]:
        cur = await self.conn.execute("SELECT * FROM vessels ORDER BY updated_at DESC LIMIT ?", (limit,))
        return [self._row_vessel(r) for r in await cur.fetchall()]

    @staticmethod
    def _row_vessel(r: aiosqlite.Row) -> VesselStatic:
        d = dict(r)
        d["updated_at"] = _dt(d["updated_at"]) or utcnow()
        d["vessel_class"] = d.get("vessel_class") or "UNKNOWN"
        d["name"] = d.get("name") or ""
        raw = d.pop("specs_filled", None)
        d["specs_filled"] = [x for x in str(raw).split(",") if x] if raw else []
        return VesselStatic(**d)

    # ---- positions ----
    async def add_positions(self, rows: Iterable[Position]) -> None:
        await self.conn.executemany(
            "INSERT INTO positions (mmsi,ts,lat,lon,sog_kn,cog_deg,heading_deg,nav_status,draught_m,source) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(p.mmsi, _iso(p.ts), p.lat, p.lon, p.sog_kn, p.cog_deg, p.heading_deg, p.nav_status, p.draught_m, p.source) for p in rows])
        await self.conn.commit()

    async def latest_positions(self, max_age_hours: float = 48) -> list[Position]:
        since = _iso(utcnow() - timedelta(hours=max_age_hours))
        cur = await self.conn.execute(
            """SELECT p.* FROM positions p JOIN (SELECT mmsi, MAX(id) AS id FROM positions WHERE ts>=? GROUP BY mmsi) m ON p.id=m.id""",
            (since,))
        return [self._row_pos(r) for r in await cur.fetchall()]

    async def track(self, mmsi: int, hours: float = 24 * 14, limit: int = 5000, newest: bool = False) -> list[Position]:
        """Positions of ``mmsi`` in the last ``hours``, oldest first.

        With ``newest=True`` the *most recent* ``limit`` rows are returned (still oldest first) instead of the
        oldest ones, so a busy vessel's latest samples are never cut off by the row cap.
        """
        since = _iso(utcnow() - timedelta(hours=hours))
        if newest:
            cur = await self.conn.execute(
                "SELECT * FROM positions WHERE mmsi=? AND ts>=? ORDER BY ts DESC LIMIT ?", (mmsi, since, limit))
            rows = [self._row_pos(r) for r in await cur.fetchall()]
            rows.reverse()
            return rows
        cur = await self.conn.execute(
            "SELECT * FROM positions WHERE mmsi=? AND ts>=? ORDER BY ts ASC LIMIT ?", (mmsi, since, limit))
        return [self._row_pos(r) for r in await cur.fetchall()]

    async def positions_between(self, start: datetime, end: datetime, limit: int = 2_000_000) -> list[Position]:
        cur = await self.conn.execute("SELECT * FROM positions WHERE ts>=? AND ts<? ORDER BY ts ASC LIMIT ?",
                                      (_iso(start), _iso(end), limit))
        return [self._row_pos(r) for r in await cur.fetchall()]

    @staticmethod
    def _row_pos(r: aiosqlite.Row) -> Position:
        d = dict(r)
        d.pop("id", None)
        d["ts"] = _dt(d["ts"])
        return Position(**d)

    # ---- cargo ----
    async def add_cargo(self, rows: Iterable[CargoEstimate]) -> None:
        await self.conn.executemany(
            "INSERT INTO cargo (mmsi,ts,draught_m,sog_kn,laden_fraction,cargo_tonnes,cargo_bbl,method,confidence,state) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(c.mmsi, _iso(c.ts), c.draught_m, c.sog_kn, c.laden_fraction, c.cargo_tonnes, c.cargo_bbl, c.method, c.confidence, c.state) for c in rows])
        await self.conn.commit()

    async def latest_cargo(self) -> dict[int, CargoEstimate]:
        cur = await self.conn.execute(
            "SELECT c.* FROM cargo c JOIN (SELECT mmsi, MAX(id) AS id FROM cargo GROUP BY mmsi) m ON c.id=m.id")
        out: dict[int, CargoEstimate] = {}
        for r in await cur.fetchall():
            d = dict(r); d.pop("id", None); d["ts"] = _dt(d["ts"])
            out[d["mmsi"]] = CargoEstimate(**d)
        return out

    async def cargo_history(self, mmsi: int, limit: int = 2000) -> list[CargoEstimate]:
        cur = await self.conn.execute("SELECT * FROM cargo WHERE mmsi=? ORDER BY ts ASC LIMIT ?", (mmsi, limit))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d.pop("id", None); d["ts"] = _dt(d["ts"]); out.append(CargoEstimate(**d))
        return out

    # ---- aircraft ----
    async def upsert_aircraft(self, rows: Iterable[Aircraft]) -> None:
        await self.conn.executemany(
            """INSERT INTO aircraft VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(icao24) DO UPDATE SET callsign=excluded.callsign, ts=excluded.ts,
               lat=excluded.lat, lon=excluded.lon, alt_m=excluded.alt_m, velocity_ms=excluded.velocity_ms, heading_deg=excluded.heading_deg,
               on_ground=excluded.on_ground, source=excluded.source""",
            [(a.icao24, a.callsign, _iso(a.ts), a.lat, a.lon, a.alt_m, a.velocity_ms, a.heading_deg, int(a.on_ground), a.source) for a in rows])
        await self.conn.commit()

    async def list_aircraft(self, max_age_minutes: float = 30) -> list[Aircraft]:
        since = _iso(utcnow() - timedelta(minutes=max_age_minutes))
        cur = await self.conn.execute("SELECT * FROM aircraft WHERE ts>=?", (since,))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d["ts"] = _dt(d["ts"]); d["on_ground"] = bool(d["on_ground"]); out.append(Aircraft(**d))
        return out

    async def aircraft_count_history(self) -> list[tuple[datetime, int]]:
        cur = await self.conn.execute("SELECT key, value FROM kv WHERE key LIKE 'aircount:%' ORDER BY key")
        return [(_dt(r["key"].split(":", 1)[1]), int(r["value"])) for r in await cur.fetchall()]

    async def record_aircraft_count(self, ts: datetime, n: int) -> None:
        await self.set_kv(f"aircount:{_iso(ts)}", str(n))

    # ---- prices ----
    async def add_prices(self, rows: Iterable[PricePoint]) -> None:
        await self.conn.executemany(
            "INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?,?)",
            [(p.symbol, _iso(p.ts), p.open, p.high, p.low, p.close, p.volume, p.source) for p in rows])
        await self.conn.commit()

    async def prices(self, symbol: str, limit: int = 2000) -> list[PricePoint]:
        cur = await self.conn.execute("SELECT * FROM prices WHERE symbol=? ORDER BY ts DESC LIMIT ?", (symbol, limit))
        rows = [dict(r) for r in await cur.fetchall()]
        rows.reverse()
        return [PricePoint(**{**d, "ts": _dt(d["ts"])}) for d in rows]

    async def latest_price(self, symbol: str) -> PricePoint | None:
        p = await self.prices(symbol, 1)
        return p[0] if p else None

    async def daily_closes(self, symbol: str, days: int = 400, end: datetime | None = None) -> list[PricePoint]:
        """One point per UTC day (the day's last stored row) for the ``days`` days up to ``end`` (default now),
        oldest first.  Aggregates in SQL so intraday rows can never crowd the daily history out of a
        row-capped read.
        """
        since = _iso((end or utcnow()) - timedelta(days=days))
        cur = await self.conn.execute(
            """SELECT symbol, MAX(ts) AS ts, open, high, low, close, volume, source
                 FROM prices WHERE symbol=? AND ts>=? GROUP BY substr(ts, 1, 10) ORDER BY ts ASC""",
            (symbol, since))
        return [PricePoint(**{**dict(r), "ts": _dt(r["ts"])}) for r in await cur.fetchall()]

    # ---- signals / regions ----
    async def add_signal(self, s: Signal) -> None:
        await self.conn.execute(
            "INSERT INTO signals (ts,name,value,zscore,direction,strength,components,explanation) VALUES (?,?,?,?,?,?,?,?)",
            (_iso(s.ts), s.name, s.value, s.zscore, s.direction, s.strength, json.dumps(s.components, default=str), s.explanation))
        await self.conn.commit()

    async def signals(self, name: str | None = None, limit: int = 500) -> list[Signal]:
        if name:
            cur = await self.conn.execute("SELECT * FROM signals WHERE name=? ORDER BY ts DESC LIMIT ?", (name, limit))
        else:
            cur = await self.conn.execute("SELECT * FROM signals ORDER BY ts DESC LIMIT ?", (limit,))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d.pop("id", None); d["ts"] = _dt(d["ts"]); d["components"] = json.loads(d["components"] or "{}")
            out.append(Signal(**d))
        out.reverse()
        return out

    async def add_region_stats(self, rows: Iterable[RegionStats]) -> None:
        await self.conn.executemany(
            "INSERT OR REPLACE INTO region_stats VALUES (?,?,?,?,?,?,?,?,?,?)",
            [(r.region, _iso(r.ts), r.vessels, r.laden_vessels, r.laden_tonnes, r.laden_bbl, r.floating_storage_bbl,
              r.loadings_bbl_per_day, r.discharges_bbl_per_day, r.avg_laden_speed_kn) for r in rows])
        await self.conn.commit()

    async def region_stats(self, region: str | None = None, limit: int = 5000,
                           since: datetime | None = None) -> list[RegionStats]:
        """Region statistics, oldest first. ``since`` bounds the read by time (uses ``ix_region_stats_ts``)."""
        where, params = [], []
        if region:
            where.append("region=?"); params.append(region)
        if since is not None:
            where.append("ts>=?"); params.append(_iso(since))
        sql = "SELECT * FROM region_stats" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts DESC LIMIT ?"
        cur = await self.conn.execute(sql, (*params, limit))
        rows = [dict(r) for r in await cur.fetchall()]
        rows.reverse()
        return [RegionStats(**{**d, "ts": _dt(d["ts"])}) for d in rows]

    # ---- trading ----
    # Every method takes ``account`` (default 'bot'); pass ``account=None`` to address all accounts at once.
    async def upsert_order(self, o: Order) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO orders (id,ts,symbol,side,qty,type,limit_price,status,broker,note,account) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (o.id, _iso(o.ts), o.symbol, o.side, o.qty, o.type, o.limit_price, o.status, o.broker, o.note,
             o.account or DEFAULT_ACCOUNT))
        await self.conn.commit()

    async def orders(self, limit: int = 500, account: str | None = DEFAULT_ACCOUNT) -> list[Order]:
        if account is None:
            cur = await self.conn.execute("SELECT * FROM orders ORDER BY ts DESC LIMIT ?", (limit,))
        else:
            cur = await self.conn.execute("SELECT * FROM orders WHERE account=? ORDER BY ts DESC LIMIT ?", (account, limit))
        return [Order(**{**dict(r), "ts": _dt(r["ts"])}) for r in await cur.fetchall()]

    async def add_fill(self, f: Fill) -> None:
        await self.conn.execute(
            "INSERT INTO fills (order_id,ts,symbol,side,qty,price,commission,account) VALUES (?,?,?,?,?,?,?,?)",
            (f.order_id, _iso(f.ts), f.symbol, f.side, f.qty, f.price, f.commission, f.account or DEFAULT_ACCOUNT))
        await self.conn.commit()

    async def fills(self, limit: int = 2000, account: str | None = DEFAULT_ACCOUNT) -> list[Fill]:
        if account is None:
            cur = await self.conn.execute("SELECT * FROM fills ORDER BY ts ASC, id ASC LIMIT ?", (limit,))
        else:
            cur = await self.conn.execute("SELECT * FROM fills WHERE account=? ORDER BY ts ASC, id ASC LIMIT ?",
                                          (account, limit))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d.pop("id", None); d["ts"] = _dt(d["ts"]); out.append(Fill(**d))
        return out

    async def add_equity(self, ts: datetime, equity: float, cash: float, account: str = DEFAULT_ACCOUNT) -> None:
        await self.conn.execute("INSERT OR REPLACE INTO equity_curve (account, ts, equity, cash) VALUES (?,?,?,?)",
                                (account or DEFAULT_ACCOUNT, _iso(ts), equity, cash))
        await self.conn.commit()

    async def equity_curve(self, limit: int = 5000, account: str | None = DEFAULT_ACCOUNT) -> list[dict[str, Any]]:
        if account is None:
            cur = await self.conn.execute("SELECT * FROM equity_curve ORDER BY ts DESC LIMIT ?", (limit,))
        else:
            cur = await self.conn.execute("SELECT * FROM equity_curve WHERE account=? ORDER BY ts DESC LIMIT ?",
                                          (account, limit))
        rows = [dict(r) for r in await cur.fetchall()]
        rows.reverse()
        return rows

    async def equity_before(self, ts: datetime, account: str = DEFAULT_ACCOUNT) -> float | None:
        """Last recorded equity strictly before ``ts`` for ``account`` (None when there is no history)."""
        cur = await self.conn.execute(
            "SELECT equity FROM equity_curve WHERE account=? AND ts<? ORDER BY ts DESC LIMIT 1", (account, _iso(ts)))
        r = await cur.fetchone()
        return float(r["equity"]) if r else None

    async def trading_accounts(self) -> list[str]:
        """Distinct account names that have any order, fill or equity row."""
        cur = await self.conn.execute(
            "SELECT account FROM orders UNION SELECT account FROM fills UNION SELECT account FROM equity_curve")
        return sorted({str(r["account"]) for r in await cur.fetchall() if r["account"]})

    async def clear_trading(self, account: str | None = DEFAULT_ACCOUNT) -> None:
        """Delete orders, fills and equity history for ``account`` (all accounts when None)."""
        for table in ("orders", "fills", "equity_curve"):
            if account is None:
                await self.conn.execute(f"DELETE FROM {table}")
            else:
                await self.conn.execute(f"DELETE FROM {table} WHERE account=?", (account,))
        await self.conn.commit()

    # ---- kv ----
    async def set_kv(self, key: str, value: str) -> None:
        await self.conn.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, value))
        await self.conn.commit()

    async def get_kv(self, key: str, default: str | None = None) -> str | None:
        cur = await self.conn.execute("SELECT value FROM kv WHERE key=?", (key,))
        r = await cur.fetchone()
        return r["value"] if r else default

    async def prune(self, keep_days: int = 60, keep_intraday_days: int = 7, keep_history_days: int = 400) -> dict[str, int]:
        """Delete old rows from every table that grows with time; returns rows deleted per table.

        * positions / cargo: older than ``keep_days``
        * prices: intraday ticks/bars (``source`` in :data:`INTRADAY_SOURCE_SUFFIXES`) older than
          ``keep_intraday_days``; daily history older than ``keep_history_days``
        * region_stats / signals / equity_curve / kv ``aircount:*``: older than ``keep_history_days``
          (the signal needs lookback + 30 d, the backtest and the 1Y market charts up to a year)
        """
        now = utcnow()
        cutoff = _iso(now - timedelta(days=keep_days))
        cutoff_intraday = _iso(now - timedelta(days=keep_intraday_days))
        cutoff_hist = _iso(now - timedelta(days=max(keep_history_days, keep_days)))
        deleted: dict[str, int] = {}

        async def _del(name: str, sql: str, params: tuple) -> None:
            cur = await self.conn.execute(sql, params)
            deleted[name] = deleted.get(name, 0) + max(cur.rowcount or 0, 0)

        await _del("positions", "DELETE FROM positions WHERE ts<?", (cutoff,))
        await _del("cargo", "DELETE FROM cargo WHERE ts<?", (cutoff,))
        intraday = " OR ".join("source LIKE ?" for _ in INTRADAY_SOURCE_SUFFIXES)
        await _del("prices_intraday", f"DELETE FROM prices WHERE ts<? AND ({intraday})",
                   (cutoff_intraday, *[f"%{sfx}" for sfx in INTRADAY_SOURCE_SUFFIXES]))
        await _del("prices", "DELETE FROM prices WHERE ts<?", (cutoff_hist,))
        await _del("region_stats", "DELETE FROM region_stats WHERE ts<?", (cutoff_hist,))
        await _del("signals", "DELETE FROM signals WHERE ts<?", (cutoff_hist,))
        await _del("equity_curve", "DELETE FROM equity_curve WHERE ts<?", (cutoff_hist,))
        await _del("kv", "DELETE FROM kv WHERE key LIKE 'aircount:%' AND key<?", (f"aircount:{cutoff_hist}",))
        await self.conn.commit()
        return deleted


_db: Database | None = None


async def get_db() -> Database:
    global _db
    if _db is None:
        _db = await Database().connect()
    return _db
