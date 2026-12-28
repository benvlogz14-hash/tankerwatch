"""Fleet analytics reads of the cargo table respect the replay partition (builder A, Donald's PR #20 thread)."""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="tw-fleet-")
os.environ.setdefault("TW_APP__DATA_DIR", _TMP)
os.environ.setdefault("TW_CONFIG", str(Path(_TMP) / "config.yaml"))

from tankerwatch import db as db_module, replay  # noqa: E402
from tankerwatch.analytics import fleet  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import CargoEstimate, Position  # noqa: E402

T0 = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)


class _Replay:
    status = "running"

    def __init__(self, rid: str) -> None:
        self.id = rid


def cargo(mmsi: int, hours: float, draught: float) -> CargoEstimate:
    return CargoEstimate(mmsi=mmsi, ts=T0 + timedelta(hours=hours), draught_m=draught, cargo_bbl=draught * 1e5,
                         cargo_tonnes=draught * 1e4, method="draught", confidence=0.6, state="laden")


def test_cargo_deltas_ignore_rows_another_replay_wrote(tmp_path: Path, monkeypatch):
    async def go():
        db = await Database(tmp_path / "fleet.sqlite").connect()
        try:
            monkeypatch.setattr(replay, "_active", None)
            await db.add_cargo([cargo(100, 0, 10.0), cargo(100, 6, 15.0), cargo(200, 1, 12.0)])
            monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
            await db.add_cargo([cargo(100, 12, 20.0), cargo(300, 2, 8.0), cargo(300, 9, 18.0)])
            monkeypatch.setattr(replay, "_active", None)
            plain = await fleet.cargo_deltas(db, T0 - timedelta(hours=1))
            monkeypatch.setattr(replay, "_active", _Replay("rp-old"))
            inside = await fleet.cargo_deltas(db, T0 - timedelta(hours=1))
            monkeypatch.setattr(replay, "_active", _Replay("rp-new"))
            other = await fleet.cargo_deltas(db, T0 - timedelta(hours=1))
            monkeypatch.setattr(replay, "_active", None)
            return plain, inside, other
        finally:
            await db.close()
    plain, inside, other = asyncio.run(go())
    assert set(plain) == {100} and plain[100][0] == 5.0                 # 10 -> 15 m; 200 has one estimate only
    assert set(inside) == {100, 300} and inside[100][0] == 10.0 and inside[300][0] == 10.0
    assert other == plain                                               # a new replay starts from the history alone


def _run(tmp_path: Path, fn):
    async def go():
        db = await Database(tmp_path / "fleet.sqlite").connect()
        try:
            return await fn(db)
        finally:
            await db.close()
    return asyncio.run(go())


def test_cargo_deltas_never_count_events_after_the_replay_clock(tmp_path: Path, monkeypatch):
    """A loading 12 h after the clock is the future: it must not reach the fleet totals, the signal or the briefing."""
    clock = T0 + timedelta(hours=6)

    async def go(db):
        await db.add_cargo([cargo(100, 0, 10.0), cargo(100, 6, 12.0), cargo(100, 18, 20.0), cargo(200, 0, 10.0), cargo(200, 18, 20.0)])
        start = T0 - timedelta(hours=1)
        asked = await fleet.cargo_deltas(db, start, clock)
        monkeypatch.setattr(fleet, "read_cap", lambda: clock)
        return asked, await fleet.cargo_deltas(db, start), await fleet.cargo_deltas(db, start, T0 + timedelta(hours=48))
    for out in _run(tmp_path, go):
        assert set(out) == {100} and out[100][0] == 2.0


def test_floating_storage_in_a_replay_leaves_the_live_memos_alone(tmp_path: Path, monkeypatch):
    ship = Position(mmsi=100, ts=T0, lat=0.0, lon=-30.0, sog_kn=0.1)       # mid-Atlantic, no port near
    track = [ship.model_copy(update={"ts": T0 - timedelta(hours=h)}) for h in range(24 * 9, -1, -6)]
    monkeypatch.setattr(db_module, "read_cap", lambda: T0)
    key = fleet.FLOATING_KV_PREFIX

    async def go(db):
        await db.add_positions(track)
        await db.set_kv(f"{key}100", (T0 + timedelta(days=5)).isoformat())   # written later than the replay clock
        await db.set_kv(f"{key}999", T0.isoformat())                         # a ship that is not still in the replay
        before = await fleet._load_floating_kv(db)
        monkeypatch.setattr(replay, "_active", _Replay("rp-1"))
        found = await fleet.floating_storage(db, [ship], {100: cargo(100, 0, 15.0)}, T0)
        monkeypatch.setattr(replay, "_active", None)
        return before, found, await fleet._load_floating_kv(db)
    before, found, after = _run(tmp_path, go)
    assert found == {100: track[0].ts} and after == before
