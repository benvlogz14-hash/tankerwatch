"""How many ships of EVERY kind the feed hears, per watched place and clock hour.

The app stores tankers only, so an empty strait and a silent receiver look the same. This count tells them apart:
the ship pulse (``trading/pulse.py``) only believes a change while the feed heard its usual number of ships all along.
Only the count is stored, never which ships they were.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from ..trading.pulse import HEARD_TABLE

Box = tuple[float, float, float, float]          # south, north, west, east


def hour_of(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0).isoformat()


class HeardCount:
    def __init__(self, places: Mapping[str, Box]) -> None:
        self.places = dict(places)
        self._ships: dict[tuple[str, str], set[int]] = {}
        self._changed: set[tuple[str, str]] = set()

    def add(self, mmsi: int, lat: float, lon: float, ts: datetime) -> None:
        for place, (south, north, west, east) in self.places.items():
            if south <= lat <= north and west <= lon <= east:
                key = (hour_of(ts), place)
                ships = self._ships.setdefault(key, set())
                if mmsi not in ships:
                    ships.add(mmsi)
                    self._changed.add(key)

    async def store(self, db: Any) -> None:
        """Write what changed. After a restart inside an hour the larger count stays."""
        if not self._changed:
            return
        changed, self._changed = self._changed, set()
        await db.conn.execute(HEARD_TABLE)
        await db.conn.executemany(
            "INSERT INTO ships_heard (hour,place,ships) VALUES (?,?,?) ON CONFLICT(hour,place) DO UPDATE SET ships=MAX(ships,excluded.ships)",
            [(hour, place, len(self._ships[hour, place])) for hour, place in changed])
        await db.conn.commit()
        for hour in sorted({h for h, _ in self._ships})[:-3]:         # late messages belong to the last hours only
            for place in self.places:
                self._ships.pop((hour, place), None)
