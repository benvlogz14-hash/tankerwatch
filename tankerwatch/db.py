"""SQLite persistence (aiosqlite). One Database instance shared via `get_db()`.

**One database per data mode** (Donald's finding 1): the file is ``<app.data_dir>/tankerwatch-<mode>.sqlite``
for ``simulation`` | ``live`` | ``hybrid`` (:func:`db_path_for_mode`), so a synthetic fleet never mixes with
real AIS/price history. A legacy ``tankerwatch.sqlite`` is renamed to the simulation file on first start.
Switching ``data_mode`` at runtime swaps the file *in place* (:meth:`Database.switch_mode`): every holder of
the shared instance (``app.state.db``, the scheduler, the bot, :func:`get_db`) follows automatically.

**Clock-capped reads** (finding 2): every time-series "latest" read ignores rows with ``ts > models.read_cap()``
(the simulated/replay clock), so a simulator or replay that wrote ahead can never leak the future to analytics,
the bot, the briefing or the UI. Reference data (``vessels`` statics) and the order/fill ledger are *not*
capped: statics have no history to hide and the paper broker must rebuild its books from every stored fill.
``equity_curve`` reads *are* capped (Donald's finding 8). Writes are never capped.

**Replay isolation of the analytics history** (Donald's PR #20 thread, "NOT repeatable yet"): ``signals``,
``region_stats`` and ``cargo`` carry a nullable ``replay_id`` too. Every write through :meth:`Database.add_signal`,
:meth:`Database.add_region_stats` and :meth:`Database.add_cargo` stamps :func:`replay_stamp` (the running replay's
id, ``NULL`` outside a replay) so no caller has to remember, and every read of those tables - the ``db.py`` readers
and the raw SQL in the analytics modules - carries :func:`replay_filter`: ``replay_id IS NULL`` outside a replay,
``(replay_id IS NULL OR replay_id = <current>)`` inside one. A replay therefore sees the stored history plus what
it computed itself, never what an earlier replay left behind, and the normal history never sees replay rows. Nothing
is deleted at replay end (the rows stay for audit, invisible); a new id never matches old rows, so every replay
starts clean. :meth:`Database.prune` leaves replay rows alone. ``region_stats`` and ``equity_curve`` are keyed with a
``replay_key TEXT NOT NULL`` partition column (``replay_id`` or ``''``) in their primary keys, so a replay's row at an
instant the history or an earlier replay already used is stored beside it, never dropped or overwriting it.

**Books partitioned by replay** (finding 3): ``orders``, ``fills`` and ``equity_curve`` carry ``replay_id``
(``NULL`` = the practice book). The ledger reads take ``replay_id`` with the default :data:`ACTIVE_REPLAY` (the
running replay's book, else the practice book), ``None`` for the practice book explicitly and :data:`ANY_REPLAY`
to lift the partition (admin, the broker's rebuild at connect).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

import aiosqlite

from .config import settings
from .models import (Aircraft, CargoEstimate, Fill, Order, Position, PricePoint, RegionStats, Signal,
                     VesselStatic, read_cap, utcnow)

log = logging.getLogger("tankerwatch.db")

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
  cargo_tonnes REAL, cargo_bbl REAL, method TEXT, confidence REAL, state TEXT, replay_id TEXT);
CREATE INDEX IF NOT EXISTS ix_cargo_mmsi_ts ON cargo(mmsi, ts);
CREATE TABLE IF NOT EXISTS aircraft (
  icao24 TEXT PRIMARY KEY, callsign TEXT, ts TEXT, lat REAL, lon REAL, alt_m REAL, velocity_ms REAL,
  heading_deg REAL, on_ground INTEGER, source TEXT);
CREATE TABLE IF NOT EXISTS prices (
  symbol TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, source TEXT,
  PRIMARY KEY(symbol, ts));
CREATE TABLE IF NOT EXISTS signals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, name TEXT, value REAL, zscore REAL, direction TEXT, strength REAL,
  components TEXT, explanation TEXT, replay_id TEXT);
CREATE INDEX IF NOT EXISTS ix_signals_name_ts ON signals(name, ts);
CREATE TABLE IF NOT EXISTS region_stats (
  region TEXT, ts TEXT, vessels INTEGER, laden_vessels INTEGER, laden_tonnes REAL, laden_bbl REAL,
  floating_storage_bbl REAL, loadings_bbl_per_day REAL, discharges_bbl_per_day REAL, avg_laden_speed_kn REAL,
  replay_id TEXT, replay_key TEXT NOT NULL DEFAULT '', PRIMARY KEY(region, ts, replay_key));
CREATE INDEX IF NOT EXISTS ix_region_stats_ts ON region_stats(ts);
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY, ts TEXT, symbol TEXT, side TEXT, qty REAL, type TEXT, limit_price REAL, status TEXT,
  broker TEXT, note TEXT, account TEXT NOT NULL DEFAULT 'bot', briefing_json TEXT, replay_id TEXT, kind TEXT);
CREATE TABLE IF NOT EXISTS fills (
  id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT, ts TEXT, symbol TEXT, side TEXT, qty REAL, price REAL, commission REAL,
  account TEXT NOT NULL DEFAULT 'bot', replay_id TEXT, bar_ts TEXT);
CREATE TABLE IF NOT EXISTS replay_notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT, replay_id TEXT NOT NULL, ts TEXT NOT NULL, account TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_replay_notes ON replay_notes(replay_id, ts);
CREATE TABLE IF NOT EXISTS equity_curve (
  account TEXT NOT NULL DEFAULT 'bot', ts TEXT, equity REAL, cash REAL, replay_id TEXT,
  replay_key TEXT NOT NULL DEFAULT '', PRIMARY KEY(account, ts, replay_key));
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""

#: Paper account every trading row belongs to unless told otherwise (the signal bot's book).
DEFAULT_ACCOUNT = "bot"

#: Columns added after the first release: (table, column, DDL type). Applied idempotently in ``connect()``
#: so an existing database upgrades in place (SQLite has no ``ADD COLUMN IF NOT EXISTS``).
MIGRATIONS: tuple[tuple[str, str, str], ...] = (
    ("vessels", "specs_filled", "TEXT"),
    ("orders", "briefing_json", "TEXT"),     # R5: the briefing an order was decided on
    ("orders", "replay_id", "TEXT"),         # replay training mode
    ("orders", "kind", "TEXT"),              # 'signal' | 'trim' | 'manual' | 'flatten'
    ("fills", "replay_id", "TEXT"),
    ("fills", "bar_ts", "TEXT"),             # the bar a replay fill was taken at (first bar after the decision)
    ("equity_curve", "replay_id", "TEXT"),   # finding 3: one equity curve per (account, replay); NULL = practice book
    ("signals", "replay_id", "TEXT"),        # replay isolation: rows a replay computed, invisible outside it
    ("region_stats", "replay_id", "TEXT"),
    ("cargo", "replay_id", "TEXT"),
)

#: Tables whose history a replay writes into and reads back (``replay_id`` partition on reads and writes).
REPLAY_HISTORY_TABLES: tuple[str, ...] = ("signals", "region_stats", "cargo")

#: Indexes created after the generic column adds (they name columns the schema script may not have had yet).
REPLAY_INDEXES: tuple[tuple[str, str], ...] = tuple(
    (f"ix_{t}_replay", f"CREATE INDEX IF NOT EXISTS ix_{t}_replay ON {t}(replay_id)") for t in REPLAY_HISTORY_TABLES)

#: Data modes that get their own database file (``data_mode`` in config).
DB_MODES: tuple[str, ...] = ("simulation", "live", "hybrid")
#: File name of databases created before one-file-per-mode; renamed to the simulation file on first start.
LEGACY_DB_NAME = "tankerwatch.sqlite"
#: SQLite WAL side files that must travel with the main file when it is renamed.
_SIDE_SUFFIXES: tuple[str, ...] = ("-wal", "-shm")


def normalise_mode(mode: str | None) -> str:
    """``simulation`` | ``live`` | ``hybrid`` (anything else, including ``None``, is ``simulation``)."""
    m = str(mode or "").strip().lower()
    return m if m in DB_MODES else "simulation"


def current_mode() -> str:
    """The configured ``data_mode`` as a normalised database mode."""
    return normalise_mode(settings.data_mode)


def db_path_for_mode(mode: str | None = None, data_dir: str | Path | None = None) -> Path:
    """``<data_dir>/tankerwatch-<mode>.sqlite`` for ``mode`` (default: the configured ``data_mode``)."""
    base = Path(data_dir) if data_dir is not None else Path(settings.get("app.data_dir"))
    return base / f"tankerwatch-{normalise_mode(mode if mode is not None else settings.data_mode)}.sqlite"


def legacy_db_path(data_dir: str | Path | None = None) -> Path:
    base = Path(data_dir) if data_dir is not None else Path(settings.get("app.data_dir"))
    return base / LEGACY_DB_NAME


def migrate_legacy_db(data_dir: str | Path | None = None) -> Path | None:
    """Rename ``tankerwatch.sqlite`` (pre per-mode builds; it held simulated data) to the simulation file.

    Runs only when the legacy file exists and the simulation file does not; WAL side files move with it.
    Returns the new path when a rename happened, else ``None``. Safe to call on every start.
    """
    legacy = legacy_db_path(data_dir)
    target = db_path_for_mode("simulation", data_dir)
    if not legacy.exists() or target.exists():
        return None
    legacy.rename(target)
    for sfx in _SIDE_SUFFIXES:
        side = legacy.with_name(legacy.name + sfx)
        if side.exists():
            try:
                side.rename(target.with_name(target.name + sfx))
            except OSError as e:  # pragma: no cover - best effort
                log.warning("could not move %s: %s", side.name, e)
    log.warning("database: renamed legacy %s -> %s (one database per data mode)", legacy.name, target.name)
    return target


def _active_replay_id() -> str | None:
    """Id of the running replay session (``replay.current_id()``), or ``None``; never raises."""
    try:
        from .replay import current_id
        return current_id()
    except Exception:  # noqa: BLE001 - replay module optional / import cycle during start-up
        return None


#: ``replay_id`` argument of the trading-ledger reads/writes (finding 3: books are partitioned by replay).
#: ``ACTIVE_REPLAY`` (the default) means "the book that is active right now": the running replay's id, or the
#: practice book (``NULL``) when no replay runs. ``None`` is the practice book explicitly. ``ANY_REPLAY`` lifts the
#: partition (admin / the paper broker rebuilding every book at connect). A real id selects that replay's book.
ACTIVE_REPLAY = "active"
ANY_REPLAY = "any"


def resolve_replay_id(replay_id: str | None) -> str | None:
    """Turn the ``replay_id`` argument into a concrete partition: ``ACTIVE_REPLAY`` -> the running replay's id
    (``None`` outside a replay); anything else unchanged (``ANY_REPLAY`` is handled by the query builders)."""
    if replay_id == ACTIVE_REPLAY:
        return _active_replay_id()
    return replay_id


def _replay_where(replay_id: str | None, column: str = "replay_id") -> tuple[list[str], list[Any]]:
    """``(where_clauses, params)`` selecting one replay partition (``None`` -> ``IS NULL``; ``ANY_REPLAY`` -> none)."""
    rid = resolve_replay_id(replay_id)
    if rid == ANY_REPLAY:
        return [], []
    if rid is None:
        return [f"{column} IS NULL"], []
    return [f"{column}=?"], [rid]


_STAMP = object()   # sentinel: "stamp by the running replay"


def replay_stamp() -> str | None:
    """What a history write stamps into ``replay_id``: the running replay's id, ``None`` outside a replay."""
    return _active_replay_id()


def replay_filter(column: str = "replay_id") -> tuple[str, list[Any]]:
    """``(sql_fragment, params)`` restricting a read of ``signals`` / ``region_stats`` / ``cargo`` to the rows the
    caller may see: the stored history (``replay_id IS NULL``) and, inside a replay, that replay's own rows.

    ``column`` may be qualified (``"c.replay_id"``). Use it as ``f"... WHERE ts<=? AND {frag}"`` and append the params;
    the fragment is parenthesised so it composes with ``AND``/``OR``. Outside a replay the fragment has no parameter.
    """
    rid = _active_replay_id()
    if rid is None:
        return f"({column} IS NULL)", []
    return f"({column} IS NULL OR {column}=?)", [rid]


def replay_filter_for(db: Any, column: str = "replay_id", table: str | None = None) -> tuple[str, list[Any]]:
    """:func:`replay_filter` through ``db.replay_filter`` when ``db`` is a :class:`Database` (so a read-only file
    without the column is handled), else the module-level predicate (duck-typed test doubles)."""
    fn = getattr(db, "replay_filter", None)
    if callable(fn):
        return fn(column, table)
    return replay_filter(column)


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


def _cap() -> str:
    """ISO form of :func:`models.read_cap` for ``ts <= ?`` predicates (one call per query)."""
    return _iso(read_cap())


def _newest_per_ship(table: str, where: str) -> str:
    """SQL for the newest row of every ship in ``table`` that satisfies ``where``.

    It hops from ship to ship in the ``(mmsi, ts)`` index and reads one row each, so it stays quick however long
    the tracks get. ``GROUP BY mmsi`` reads every row: 2.5 s after two days of the live world feed."""
    return f"""WITH RECURSIVE ships(mmsi) AS (
                 SELECT MIN(mmsi) FROM {table}
                 UNION ALL SELECT (SELECT MIN(mmsi) FROM {table} WHERE mmsi>ships.mmsi) FROM ships WHERE ships.mmsi IS NOT NULL)
               SELECT t.* FROM ships JOIN {table} t ON t.id=(
                 SELECT id FROM {table} WHERE mmsi=ships.mmsi AND {where} ORDER BY ts DESC, id DESC LIMIT 1)
               WHERE ships.mmsi IS NOT NULL"""


class Database:
    """Async repository over one SQLite file.

    ``Database()`` opens the file of the configured ``data_mode``; ``Database(path)`` a specific file (tests,
    research scratch DBs); ``Database(mode="live")`` the file of another mode. :attr:`mode` is the mode the
    open file belongs to (``None`` for an explicit path).
    """

    def __init__(self, path: Optional[Path | str] = None, mode: str | None = None):
        if path is not None:
            self.path = Path(path)
            self.mode: str | None = normalise_mode(mode) if mode else None
        else:
            self.mode = normalise_mode(mode if mode is not None else settings.data_mode)
            self.path = db_path_for_mode(self.mode)
        self._conn: aiosqlite.Connection | None = None

    #: Tables of :data:`REPLAY_HISTORY_TABLES` whose ``replay_id`` column exists in the open file (set at connect;
    #: a read-only database created by an older build may lack it, and then its reads use no partition).
    _replay_tables: frozenset[str] = frozenset(REPLAY_HISTORY_TABLES)

    def replay_filter(self, column: str = "replay_id", table: str | None = None) -> tuple[str, list[Any]]:
        """:func:`replay_filter` for this file: ``("(1=1)", [])`` when ``table`` (one of
        :data:`REPLAY_HISTORY_TABLES`) has no ``replay_id`` column in this database (read-only, unmigrated file)."""
        if table is not None and table not in self._replay_tables:
            return "(1=1)", []
        return replay_filter(column)

    async def _detect_replay_columns(self) -> None:
        have = set()
        for table in REPLAY_HISTORY_TABLES:
            try:
                cols = {c["name"] for c in await self._columns(table)}
            except Exception:  # noqa: BLE001 - table absent
                cols = set()
            if "replay_id" in cols:
                have.add(table)
        self._replay_tables = frozenset(have)

    async def connect(self) -> "Database":
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.mode is not None and self.path == db_path_for_mode(self.mode, self.path.parent):
                migrate_legacy_db(self.path.parent)
            self._conn = await aiosqlite.connect(self.path)
            self._conn.row_factory = aiosqlite.Row
            await self._conn.executescript(SCHEMA)
            await self._conn.commit()
            await self._migrate()
            await self._detect_replay_columns()
            log.info("database open: %s%s", self.path, f" (mode {self.mode})" if self.mode else "")
        return self

    async def reopen(self, path: Path | str, mode: str | None = None) -> "Database":
        """Close the current file and open ``path`` *on this instance* (every holder follows)."""
        await self.close()
        self.path = Path(path)
        self.mode = normalise_mode(mode) if mode else None
        return await self.connect()

    async def switch_mode(self, mode: str | None = None) -> bool:
        """Open the database of ``mode`` (default: the configured ``data_mode``) if it is not already open.

        Returns True when the file changed. Used by the scheduler when ``data_mode`` changes at runtime.
        """
        mode = normalise_mode(mode if mode is not None else settings.data_mode)
        target = db_path_for_mode(mode)
        if self._conn is not None and self.path == target:
            self.mode = mode
            return False
        old = self.path
        await self.reopen(target, mode)
        log.warning("database: switched %s -> %s (data_mode %s)", old.name, target.name, mode)
        return True

    def info(self) -> dict[str, Any]:
        """``{path, mode, connected}`` for ``/api/status`` and logs."""
        return {"path": str(self.path), "mode": self.mode, "connected": self._conn is not None}

    async def _columns(self, table: str) -> list[dict[str, Any]]:
        cur = await self.conn.execute(f"PRAGMA table_info({table})")
        return [dict(r) for r in await cur.fetchall()]

    async def _rekey_with_replay_key(self, table: str, ddl: str, columns: tuple[str, ...], key: tuple[str, ...],
                                     defaults: dict[str, str] | None = None, indexes: tuple[str, ...] = ()) -> bool:
        """Recreate ``table`` as ``CREATE TABLE <table> (<ddl>)`` - whose primary key is ``key + (replay_key,)`` -
        when the existing table lacks ``replay_key`` in its primary key or one of ``columns``. Rows are copied
        column by column (a missing column takes ``defaults[col]``, else NULL); ``replay_id`` is kept when present
        and ``replay_key`` becomes ``COALESCE(replay_id, '')``: history rows (``NULL``) share the ``''`` partition,
        replay rows their id. Returns True when the table was recreated. Idempotent."""
        info = await self._columns(table)
        names = {c["name"] for c in info}
        pk = {c["name"] for c in info if c["pk"]}
        want_pk = set(key) | {"replay_key"}
        if names and "replay_key" in names and pk == want_pk and set(columns) <= names:
            return False
        defaults = defaults or {}
        select = ", ".join(col if col in names else defaults.get(col, "NULL") for col in columns)
        rid = "replay_id" if "replay_id" in names else "NULL"
        rkey = "COALESCE(replay_id, '')" if "replay_id" in names else "''"
        tmp = f"{table}_new"
        await self.conn.execute(f"DROP TABLE IF EXISTS {tmp}")
        await self.conn.execute(f"CREATE TABLE {tmp} ({ddl})")
        if names:
            await self.conn.execute(
                f"INSERT OR REPLACE INTO {tmp} ({', '.join(columns)}, replay_id, replay_key) "
                f"SELECT {select}, {rid}, {rkey} FROM {table}")
            await self.conn.execute(f"DROP TABLE {table}")
        await self.conn.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
        for stmt in indexes:
            await self.conn.execute(stmt)
        log.info("database: %s re-keyed with replay_key (PRIMARY KEY(%s, replay_key))", table, ", ".join(key))
        return True

    async def _migrate(self) -> None:
        """Bring a database created by an older build up to the current schema.

        * generic ``MIGRATIONS`` add missing columns (SQLite has no ``ADD COLUMN IF NOT EXISTS``).
        * ``orders`` / ``fills`` gain ``account TEXT NOT NULL DEFAULT 'bot'`` (existing rows become the bot's).
        * ``equity_curve`` used to be keyed by ``ts`` alone, then by ``(account, ts)``; it is recreated with
          ``PRIMARY KEY(account, ts, replay_key)`` and the old rows are copied over (account ``'bot'`` when the
          column was missing, ``replay_key = COALESCE(replay_id, '')``).
        * ``region_stats`` used to be keyed by ``(region, ts)``; it is recreated with ``PRIMARY KEY(region, ts,
          replay_key)`` the same way, so a replay's hold-point row at an instant the history (or an earlier replay)
          already used is stored in its own partition instead of colliding (found by Donald's acceptance test: run 2
          of two identical step replays otherwise lost every hold row and R5 blocked its bot).
        """
        for table in ("orders", "fills"):
            cols = {c["name"] for c in await self._columns(table)}
            if "account" not in cols:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN account TEXT NOT NULL DEFAULT '{DEFAULT_ACCOUNT}'")
        await self._rekey_with_replay_key(
            "equity_curve",
            "account TEXT NOT NULL DEFAULT 'bot', ts TEXT, equity REAL, cash REAL, replay_id TEXT, "
            "replay_key TEXT NOT NULL DEFAULT '', PRIMARY KEY(account, ts, replay_key)",
            ("account", "ts", "equity", "cash"), ("account", "ts"),
            defaults={"account": f"'{DEFAULT_ACCOUNT}'"})
        await self._rekey_with_replay_key(
            "region_stats",
            "region TEXT, ts TEXT, vessels INTEGER, laden_vessels INTEGER, laden_tonnes REAL, laden_bbl REAL, "
            "floating_storage_bbl REAL, loadings_bbl_per_day REAL, discharges_bbl_per_day REAL, avg_laden_speed_kn REAL, "
            "replay_id TEXT, replay_key TEXT NOT NULL DEFAULT '', PRIMARY KEY(region, ts, replay_key)",
            ("region", "ts", "vessels", "laden_vessels", "laden_tonnes", "laden_bbl", "floating_storage_bbl",
             "loadings_bbl_per_day", "discharges_bbl_per_day", "avg_laden_speed_kn"), ("region", "ts"),
            indexes=("CREATE INDEX IF NOT EXISTS ix_region_stats_ts ON region_stats(ts)",))
        # generic column adds run last so a just-recreated table gets any column it still lacks
        for table, column, ddl in MIGRATIONS:
            cols = {c["name"] for c in await self._columns(table)}
            if column not in cols:
                await self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        # indexes on columns the generic adds may just have created (idempotent)
        for _name, ddl in REPLAY_INDEXES:
            await self.conn.execute(ddl)
        await self.conn.commit()
        await self._restamp_daily_bars()

    async def _restamp_daily_bars(self) -> int:
        """One-time re-stamp of daily price bars to the END of their day (Donald's PR #20 finding 4a).

        Daily bars (``source`` ending ``:1d``: ``yahoo:1d``, ``yfinance:1d``, ``simulator:1d``, ``sim:1d``) used to
        be stored at ``D 00:00:00`` while holding D's close, so under the clock cap a day's close was visible 14+
        hours before the day was over. Every such row whose time is not already ``23:59:59`` is moved to
        ``D 23:59:59+00:00`` of its (UTC) calendar day; the label (the date) is unchanged, so the chart, compare
        and markets code that groups by date sees the same days. The primary key is ``(symbol, ts)``: when a row
        already sits at the target instant, a daily bar already there is the newer ingest and wins (the old
        midnight row is dropped); an intraday tick there gives way to the daily bar. Idempotent (keyed on the
        time of day and the ``:1d`` tag) and logged once, only when rows were moved. Returns the number moved.
        """
        cur = await self.conn.execute(
            "SELECT symbol, ts, source FROM prices WHERE source LIKE '%:1d' AND time(ts) <> '23:59:59' ORDER BY ts")
        rows = [dict(r) for r in await cur.fetchall()]
        if not rows:
            return 0
        moved = dropped = 0
        for r in rows:
            target = f"{r['ts'][:10]}T23:59:59+00:00"
            cur = await self.conn.execute("SELECT source FROM prices WHERE symbol=? AND ts=?", (r["symbol"], target))
            hit = await cur.fetchone()
            if hit is not None and str(hit["source"] or "").endswith(":1d"):
                # a daily bar already stamped at the end of the day: keep that newer row, drop the midnight one
                await self.conn.execute("DELETE FROM prices WHERE symbol=? AND ts=?", (r["symbol"], r["ts"]))
                dropped += 1
                continue
            if hit is not None:
                await self.conn.execute("DELETE FROM prices WHERE symbol=? AND ts=?", (r["symbol"], target))
            await self.conn.execute("UPDATE prices SET ts=? WHERE symbol=? AND ts=?", (target, r["symbol"], r["ts"]))
            moved += 1
        await self.conn.commit()
        log.warning("prices: re-stamped %d daily bars (source *:1d) to 23:59:59 of their day%s (finding 4a, one-time)",
                    moved, f", dropped {dropped} superseded by a bar already at the end of day" if dropped else "")
        return moved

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
        """Newest position per vessel within ``max_age_hours`` of the clock (never past :func:`read_cap`)."""
        cap = _cap()
        since = _iso(read_cap() - timedelta(hours=max_age_hours))
        cur = await self.conn.execute(
            _newest_per_ship("positions", "ts>=? AND ts<=?"), (since, cap))
        return [self._row_pos(r) for r in await cur.fetchall()]

    async def track(self, mmsi: int, hours: float = 24 * 14, limit: int = 5000, newest: bool = False) -> list[Position]:
        """Positions of ``mmsi`` in the last ``hours``, oldest first.

        With ``newest=True`` the *most recent* ``limit`` rows are returned (still oldest first) instead of the
        oldest ones, so a busy vessel's latest samples are never cut off by the row cap.
        """
        cap = _cap()
        since = _iso(read_cap() - timedelta(hours=hours))
        if newest:
            cur = await self.conn.execute(
                "SELECT * FROM positions WHERE mmsi=? AND ts>=? AND ts<=? ORDER BY ts DESC LIMIT ?",
                (mmsi, since, cap, limit))
            rows = [self._row_pos(r) for r in await cur.fetchall()]
            rows.reverse()
            return rows
        cur = await self.conn.execute(
            "SELECT * FROM positions WHERE mmsi=? AND ts>=? AND ts<=? ORDER BY ts ASC LIMIT ?",
            (mmsi, since, cap, limit))
        return [self._row_pos(r) for r in await cur.fetchall()]

    async def positions_between(self, start: datetime, end: datetime, limit: int = 2_000_000) -> list[Position]:
        """Positions with ``start <= ts < end`` (``end`` is clamped to :func:`read_cap`), oldest first."""
        end_s = min(_iso(end), _cap())
        cur = await self.conn.execute("SELECT * FROM positions WHERE ts>=? AND ts<? ORDER BY ts ASC LIMIT ?",
                                      (_iso(start), end_s, limit))
        return [self._row_pos(r) for r in await cur.fetchall()]

    @staticmethod
    def _row_pos(r: aiosqlite.Row) -> Position:
        d = dict(r)
        d.pop("id", None)
        d["ts"] = _dt(d["ts"])
        return Position(**d)

    # ---- cargo ----
    async def add_cargo(self, rows: Iterable[CargoEstimate], replay_id: Any = _STAMP) -> None:
        """Store cargo estimates, stamped with the running replay's id (``NULL`` outside a replay) unless the
        caller says which partition the rows belong to (``replay_id=None``: live history, whatever the clock)."""
        rid = replay_stamp() if replay_id is _STAMP else replay_id
        await self.conn.executemany(
            "INSERT INTO cargo (mmsi,ts,draught_m,sog_kn,laden_fraction,cargo_tonnes,cargo_bbl,method,confidence,state,replay_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(c.mmsi, _iso(c.ts), c.draught_m, c.sog_kn, c.laden_fraction, c.cargo_tonnes, c.cargo_bbl, c.method, c.confidence,
              c.state, rid) for c in rows])
        await self.conn.commit()

    @staticmethod
    def _row_cargo(r: aiosqlite.Row) -> CargoEstimate:
        d = dict(r); d.pop("id", None); d.pop("replay_id", None); d["ts"] = _dt(d["ts"])
        return CargoEstimate(**d)

    async def latest_cargo(self) -> dict[int, CargoEstimate]:
        """Newest cargo estimate per vessel at or before :func:`read_cap`, in the visible replay partition."""
        frag, params = self.replay_filter(table="cargo")
        cur = await self.conn.execute(
            _newest_per_ship("cargo", f"ts<=? AND {frag}"), (_cap(), *params))
        out: dict[int, CargoEstimate] = {}
        for r in await cur.fetchall():
            c = self._row_cargo(r)
            out[c.mmsi] = c
        return out

    async def cargo_history(self, mmsi: int, limit: int = 2000) -> list[CargoEstimate]:
        frag, params = self.replay_filter(table="cargo")
        cur = await self.conn.execute(f"SELECT * FROM cargo WHERE mmsi=? AND ts<=? AND {frag} ORDER BY ts ASC LIMIT ?",
                                      (mmsi, _cap(), *params, limit))
        return [self._row_cargo(r) for r in await cur.fetchall()]

    # ---- aircraft ----
    async def upsert_aircraft(self, rows: Iterable[Aircraft]) -> None:
        await self.conn.executemany(
            """INSERT INTO aircraft VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(icao24) DO UPDATE SET callsign=excluded.callsign, ts=excluded.ts,
               lat=excluded.lat, lon=excluded.lon, alt_m=excluded.alt_m, velocity_ms=excluded.velocity_ms, heading_deg=excluded.heading_deg,
               on_ground=excluded.on_ground, source=excluded.source""",
            [(a.icao24, a.callsign, _iso(a.ts), a.lat, a.lon, a.alt_m, a.velocity_ms, a.heading_deg, int(a.on_ground), a.source) for a in rows])
        await self.conn.commit()

    async def list_aircraft(self, max_age_minutes: float = 30) -> list[Aircraft]:
        since = _iso(read_cap() - timedelta(minutes=max_age_minutes))
        cur = await self.conn.execute("SELECT * FROM aircraft WHERE ts>=? AND ts<=?", (since, _cap()))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d["ts"] = _dt(d["ts"]); d["on_ground"] = bool(d["on_ground"]); out.append(Aircraft(**d))
        return out

    async def aircraft_count_history(self) -> list[tuple[datetime, int]]:
        cur = await self.conn.execute("SELECT key, value FROM kv WHERE key LIKE 'aircount:%' AND key<=? ORDER BY key",
                                      (f"aircount:{_cap()}",))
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
        """The newest ``limit`` rows of ``symbol`` at or before :func:`read_cap`, oldest first."""
        cur = await self.conn.execute("SELECT * FROM prices WHERE symbol=? AND ts<=? ORDER BY ts DESC LIMIT ?",
                                      (symbol, _cap(), limit))
        rows = [dict(r) for r in await cur.fetchall()]
        rows.reverse()
        return [PricePoint(**{**d, "ts": _dt(d["ts"])}) for d in rows]

    async def latest_price(self, symbol: str) -> PricePoint | None:
        p = await self.prices(symbol, 1)
        return p[0] if p else None

    async def price_bars_between(self, symbols: Iterable[str], start: datetime, end: datetime, *,
                                 uncapped: bool = False, limit: int = 1_000_000) -> list[PricePoint]:
        """Rows of ``symbols`` with ``start <= ts <= end`` ordered by ``(ts, symbol)``.

        Capped at :func:`read_cap` like every read unless ``uncapped=True``, which exists for the **replay
        driver only**: it must pre-load the bars it is about to play forward. Nothing else may read the future.
        """
        syms = [str(s) for s in symbols]
        if not syms:
            return []
        end_s = _iso(end) if uncapped else min(_iso(end), _cap())
        marks = ",".join("?" for _ in syms)
        cur = await self.conn.execute(
            f"SELECT * FROM prices WHERE symbol IN ({marks}) AND ts>=? AND ts<=? ORDER BY ts ASC, symbol ASC LIMIT ?",
            (*syms, _iso(start), end_s, limit))
        return [PricePoint(**{**dict(r), "ts": _dt(r["ts"])}) for r in await cur.fetchall()]

    async def price_span(self, symbols: Iterable[str]) -> tuple[datetime | None, datetime | None]:
        """``(earliest, latest)`` stored timestamp over ``symbols`` — a coverage check, deliberately uncapped
        (it tells the replay which window the history can serve; it returns no price values)."""
        syms = [str(s) for s in symbols]
        if not syms:
            return None, None
        marks = ",".join("?" for _ in syms)
        cur = await self.conn.execute(f"SELECT MIN(ts) AS lo, MAX(ts) AS hi FROM prices WHERE symbol IN ({marks})", syms)
        r = await cur.fetchone()
        return (_dt(r["lo"]) if r and r["lo"] else None, _dt(r["hi"]) if r and r["hi"] else None)

    async def daily_closes(self, symbol: str, days: int = 400, end: datetime | None = None) -> list[PricePoint]:
        """One point per UTC day (the day's last stored row) for the ``days`` days up to ``end`` (default now),
        oldest first.  Aggregates in SQL so intraday rows can never crowd the daily history out of a
        row-capped read.
        """
        cap = read_cap()
        end = min(end, cap) if end is not None else cap
        since = _iso(end - timedelta(days=days))
        cur = await self.conn.execute(
            """SELECT symbol, MAX(ts) AS ts, open, high, low, close, volume, source
                 FROM prices WHERE symbol=? AND ts>=? AND ts<=? GROUP BY substr(ts, 1, 10) ORDER BY ts ASC""",
            (symbol, since, _iso(end)))
        return [PricePoint(**{**dict(r), "ts": _dt(r["ts"])}) for r in await cur.fetchall()]

    # ---- signals / regions ----
    async def add_signal(self, s: Signal) -> None:
        """Store a signal row, stamped with the running replay's id (``NULL`` outside a replay)."""
        await self.conn.execute(
            "INSERT INTO signals (ts,name,value,zscore,direction,strength,components,explanation,replay_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (_iso(s.ts), s.name, s.value, s.zscore, s.direction, s.strength, json.dumps(s.components, default=str), s.explanation,
             replay_stamp()))
        await self.conn.commit()

    async def signals(self, name: str | None = None, limit: int = 500) -> list[Signal]:
        """Signals at or before :func:`read_cap` in the visible replay partition, oldest first."""
        frag, rparams = self.replay_filter(table="signals")
        where, params = ["ts<=?", frag], [_cap(), *rparams]
        if name:
            where.insert(0, "name=?"); params.insert(0, name)
        cur = await self.conn.execute("SELECT * FROM signals WHERE " + " AND ".join(where) + " ORDER BY ts DESC LIMIT ?",
                                      (*params, limit))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d.pop("id", None); d.pop("replay_id", None)
            d["ts"] = _dt(d["ts"]); d["components"] = json.loads(d["components"] or "{}")
            out.append(Signal(**d))
        out.reverse()
        return out

    async def add_region_stats(self, rows: Iterable[RegionStats]) -> None:
        """Store (or refresh) region statistics, stamped with the running replay's id.

        The table is keyed by ``(region, ts, replay_key)`` with ``replay_key = replay_id or ''``: a row only ever
        replaces one of the **same partition**, so a replay recomputing the fleet totals at an instant where the
        stored history (or an earlier replay) already has a row keeps its own row and never touches the others
        (two identical step replays hold at the same instants and each must see its own row).
        """
        rid = replay_stamp()
        await self.conn.executemany(
            "INSERT OR REPLACE INTO region_stats (region, ts, vessels, laden_vessels, laden_tonnes, laden_bbl, "
            "floating_storage_bbl, loadings_bbl_per_day, discharges_bbl_per_day, avg_laden_speed_kn, replay_id, replay_key) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [(r.region, _iso(r.ts), r.vessels, r.laden_vessels, r.laden_tonnes, r.laden_bbl, r.floating_storage_bbl,
              r.loadings_bbl_per_day, r.discharges_bbl_per_day, r.avg_laden_speed_kn, rid, rid or "") for r in rows])
        await self.conn.commit()

    async def region_stats(self, region: str | None = None, limit: int = 5000,
                           since: datetime | None = None) -> list[RegionStats]:
        """Region statistics at or before :func:`read_cap` in the visible replay partition, oldest first. ``since``
        bounds the read by time (uses ``ix_region_stats_ts``)."""
        frag, rparams = self.replay_filter(table="region_stats")
        where, params = ["ts<=?", frag], [_cap(), *rparams]
        if region:
            where.append("region=?"); params.append(region)
        if since is not None:
            where.append("ts>=?"); params.append(_iso(since))
        sql = "SELECT * FROM region_stats WHERE " + " AND ".join(where) + " ORDER BY ts DESC LIMIT ?"
        cur = await self.conn.execute(sql, (*params, limit))
        rows = [dict(r) for r in await cur.fetchall()]
        rows.reverse()
        for d in rows:
            d.pop("replay_id", None); d.pop("replay_key", None)
        return [RegionStats(**{**d, "ts": _dt(d["ts"])}) for d in rows]

    # ---- trading ----
    # Every method takes ``account`` (default 'bot'); pass ``account=None`` to address all accounts at once.
    async def upsert_order(self, o: Order) -> None:
        """Insert or update an order. ``briefing_json`` / ``replay_id`` left ``None`` by the caller keep the
        stored value (status updates never wipe them); a new order placed while a replay runs is stamped with
        the active ``replay_id`` automatically, and the model is updated in place so callers see it."""
        rid = getattr(o, "replay_id", None) or _active_replay_id()
        bj = getattr(o, "briefing_json", None)
        kind = getattr(o, "kind", None)
        await self.conn.execute(
            "INSERT INTO orders (id,ts,symbol,side,qty,type,limit_price,status,broker,note,account,briefing_json,replay_id,kind) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET ts=excluded.ts, symbol=excluded.symbol, side=excluded.side, qty=excluded.qty, "
            "type=excluded.type, limit_price=excluded.limit_price, status=excluded.status, broker=excluded.broker, "
            "note=excluded.note, account=excluded.account, "
            "briefing_json=COALESCE(excluded.briefing_json, orders.briefing_json), "
            "replay_id=COALESCE(excluded.replay_id, orders.replay_id), "
            "kind=COALESCE(excluded.kind, orders.kind)",
            (o.id, _iso(o.ts), o.symbol, o.side, o.qty, o.type, o.limit_price, o.status, o.broker, o.note,
             o.account or DEFAULT_ACCOUNT, bj, rid, kind))
        await self.conn.commit()
        if rid and getattr(o, "replay_id", None) is None:
            try:
                o.replay_id = rid
            except Exception:  # noqa: BLE001 - frozen/foreign order object
                pass

    @staticmethod
    def _row_order(r: aiosqlite.Row) -> Order:
        d = dict(r)
        d["ts"] = _dt(d["ts"])
        return Order(**d)

    async def orders(self, limit: int = 500, account: str | None = DEFAULT_ACCOUNT,
                     replay_id: str | None = ACTIVE_REPLAY, upto: datetime | None = None) -> list[Order]:
        """Newest first. ``account=None`` = every account. ``replay_id``: the active book by default (the running
        replay's, else the practice book), ``None`` = practice rows only, ``ANY_REPLAY`` = every partition. ``upto`` hides rows after that time (display reads during a
        replay); the ledger itself is never capped for the broker rebuild."""
        where, params = _replay_where(replay_id)
        if account is not None:
            where.append("account=?"); params.append(account)
        if upto is not None:
            where.append("ts<=?"); params.append(_iso(upto))
        sql = "SELECT * FROM orders" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts DESC LIMIT ?"
        cur = await self.conn.execute(sql, (*params, limit))
        return [self._row_order(r) for r in await cur.fetchall()]

    async def add_fill(self, f: Fill) -> None:
        """Store a fill; a fill without ``replay_id`` during a replay is stamped with the active session."""
        rid = getattr(f, "replay_id", None) or _active_replay_id()
        bar_ts = getattr(f, "bar_ts", None)
        await self.conn.execute(
            "INSERT INTO fills (order_id,ts,symbol,side,qty,price,commission,account,replay_id,bar_ts) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f.order_id, _iso(f.ts), f.symbol, f.side, f.qty, f.price, f.commission, f.account or DEFAULT_ACCOUNT, rid,
             _iso(bar_ts) if bar_ts else None))
        await self.conn.commit()
        if rid and getattr(f, "replay_id", None) is None:
            try:
                f.replay_id = rid
            except Exception:  # noqa: BLE001
                pass

    async def fills(self, limit: int = 2000, account: str | None = DEFAULT_ACCOUNT,
                    replay_id: str | None = ACTIVE_REPLAY, upto: datetime | None = None) -> list[Fill]:
        """Oldest first. ``account=None`` = every account. ``replay_id`` as in :meth:`orders` (active book by default,
        ``None`` = practice, ``ANY_REPLAY`` = all); ``upto`` as in :meth:`orders`."""
        where, params = _replay_where(replay_id)
        if account is not None:
            where.append("account=?"); params.append(account)
        if upto is not None:
            where.append("ts<=?"); params.append(_iso(upto))
        sql = "SELECT * FROM fills" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY ts ASC, id ASC LIMIT ?"
        cur = await self.conn.execute(sql, (*params, limit))
        out = []
        for r in await cur.fetchall():
            d = dict(r); d.pop("id", None); d["ts"] = _dt(d["ts"]); d["bar_ts"] = _dt(d.get("bar_ts"))
            out.append(Fill(**d))
        return out

    # ---- replay notes (append-only: written at the replay clock, never edited or deleted) ----
    async def add_replay_note(self, replay_id: str, ts: datetime, account: str, text: str) -> dict[str, Any]:
        cur = await self.conn.execute(
            "INSERT INTO replay_notes (replay_id, ts, account, text) VALUES (?,?,?,?)",
            (replay_id, _iso(ts), account, text))
        await self.conn.commit()
        return {"id": cur.lastrowid, "replay_id": replay_id, "ts": _iso(ts), "account": account, "text": text}

    async def replay_notes(self, replay_id: str, limit: int = 10_000) -> list[dict[str, Any]]:
        """Notes of one replay, oldest first: ``[{id, replay_id, ts, account, text}]`` (``ts`` ISO string)."""
        cur = await self.conn.execute(
            "SELECT * FROM replay_notes WHERE replay_id=? ORDER BY ts ASC, id ASC LIMIT ?", (replay_id, limit))
        return [dict(r) for r in await cur.fetchall()]

    async def add_equity(self, ts: datetime, equity: float, cash: float, account: str = DEFAULT_ACCOUNT,
                         replay_id: str | None = ACTIVE_REPLAY) -> None:
        """Store an equity snapshot. ``replay_id`` defaults to the running replay's id (``NULL`` outside a replay),
        so a snapshot taken during a replay belongs to that replay's book (finding 3). The key is ``(account, ts,
        replay_key)``: a replay's snapshot at a bar instant never replaces the practice book's or another replay's
        row at the same instant (the rows stay for audit and a finished replay's score does not change)."""
        rid = resolve_replay_id(replay_id)
        if rid == ANY_REPLAY:
            rid = None
        await self.conn.execute(
            "INSERT OR REPLACE INTO equity_curve (account, ts, equity, cash, replay_id, replay_key) VALUES (?,?,?,?,?,?)",
            (account or DEFAULT_ACCOUNT, _iso(ts), equity, cash, rid, rid or ""))
        await self.conn.commit()

    @staticmethod
    def _equity_rows(rows: Iterable[aiosqlite.Row]) -> list[dict[str, Any]]:
        out = []
        for r in rows:
            d = dict(r); d.pop("replay_key", None); out.append(d)
        return out

    async def equity_curve(self, limit: int = 5000, account: str | None = DEFAULT_ACCOUNT,
                           replay_id: str | None = ACTIVE_REPLAY) -> list[dict[str, Any]]:
        """Newest ``limit`` rows at or before :func:`read_cap` (finding 8: never a row from the real present during
        a replay), oldest first, from one replay partition (:meth:`orders` semantics for ``replay_id``)."""
        where, params = _replay_where(replay_id)
        where.append("ts<=?"); params.append(_cap())
        if account is not None:
            where.append("account=?"); params.append(account)
        sql = "SELECT * FROM equity_curve WHERE " + " AND ".join(where) + " ORDER BY ts DESC LIMIT ?"
        cur = await self.conn.execute(sql, (*params, limit))
        rows = self._equity_rows(await cur.fetchall())
        rows.reverse()
        return rows

    async def equity_between(self, start: datetime, end: datetime, account: str = DEFAULT_ACCOUNT,
                             limit: int = 100_000, replay_id: str | None = ACTIVE_REPLAY) -> list[dict[str, Any]]:
        """Equity rows of ``account`` with ``start <= ts <= min(end, read_cap)``, oldest first (replay scoring:
        pass ``replay_id=<the replay's id>`` so a finished replay is scored from its own rows)."""
        where, params = _replay_where(replay_id)
        where += ["account=?", "ts>=?", "ts<=?"]
        params += [account, _iso(start), min(_iso(end), _cap())]
        cur = await self.conn.execute(
            "SELECT * FROM equity_curve WHERE " + " AND ".join(where) + " ORDER BY ts ASC LIMIT ?", (*params, limit))
        return self._equity_rows(await cur.fetchall())

    async def equity_before(self, ts: datetime, account: str = DEFAULT_ACCOUNT,
                            replay_id: str | None = ACTIVE_REPLAY) -> float | None:
        """Last recorded equity strictly before ``ts`` (and at or before :func:`read_cap`) for ``account`` in one
        replay partition; ``None`` when there is no history (a replay book always starts at ``starting_cash``)."""
        where, params = _replay_where(replay_id)
        where += ["account=?", "ts<?"]
        params += [account, min(_iso(ts), _cap())]
        cur = await self.conn.execute(
            "SELECT equity FROM equity_curve WHERE " + " AND ".join(where) + " ORDER BY ts DESC LIMIT 1", params)
        r = await cur.fetchone()
        return float(r["equity"]) if r else None

    async def cancel_replay_orders(self, replay_id: str, note: str = "replay ended") -> int:
        """Finding 10: mark every order of ``replay_id`` that is still resting (``new``/``submitted``/``partial``)
        ``cancelled`` with ``note`` appended. Returns the number of rows changed. Idempotent."""
        if not replay_id:
            return 0
        cur = await self.conn.execute(
            "UPDATE orders SET status='cancelled', note=CASE WHEN note IS NULL OR note='' THEN ? ELSE note || ' | ' || ? END "
            "WHERE replay_id=? AND status IN ('new','submitted','partial')", (note, note, replay_id))
        await self.conn.commit()
        return max(cur.rowcount or 0, 0)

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

        Rows a replay wrote (``replay_id`` not NULL in ``cargo`` / ``region_stats`` / ``signals`` / ``equity_curve``)
        are left alone: they are invisible outside their replay and kept for audit.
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
        await _del("cargo", "DELETE FROM cargo WHERE ts<? AND replay_id IS NULL", (cutoff,))
        intraday = " OR ".join("source LIKE ?" for _ in INTRADAY_SOURCE_SUFFIXES)
        await _del("prices_intraday", f"DELETE FROM prices WHERE ts<? AND ({intraday})",
                   (cutoff_intraday, *[f"%{sfx}" for sfx in INTRADAY_SOURCE_SUFFIXES]))
        await _del("prices", "DELETE FROM prices WHERE ts<?", (cutoff_hist,))
        await _del("region_stats", "DELETE FROM region_stats WHERE ts<? AND replay_id IS NULL", (cutoff_hist,))
        await _del("signals", "DELETE FROM signals WHERE ts<? AND replay_id IS NULL", (cutoff_hist,))
        await _del("equity_curve", "DELETE FROM equity_curve WHERE ts<? AND replay_id IS NULL", (cutoff_hist,))
        await _del("kv", "DELETE FROM kv WHERE key LIKE 'aircount:%' AND key<?", (f"aircount:{cutoff_hist}",))
        await self.conn.commit()
        return deleted


_db: Database | None = None


async def get_db() -> Database:
    """Process-wide shared instance (the database of the configured ``data_mode``)."""
    global _db
    if _db is None:
        _db = await Database().connect()
    return _db


__all__ = ["Database", "get_db", "DEFAULT_ACCOUNT", "DB_MODES", "LEGACY_DB_NAME", "MIGRATIONS", "SCHEMA",
           "ACTIVE_REPLAY", "ANY_REPLAY", "resolve_replay_id", "replay_filter", "replay_filter_for", "replay_stamp", "REPLAY_HISTORY_TABLES",
           "db_path_for_mode", "legacy_db_path", "migrate_legacy_db", "normalise_mode", "current_mode"]
