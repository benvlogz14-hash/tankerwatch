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

from tankerwatch import replay  # noqa: E402
from tankerwatch.analytics import fleet  # noqa: E402
from tankerwatch.db import Database  # noqa: E402
from tankerwatch.models import CargoEstimate  # noqa: E402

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
