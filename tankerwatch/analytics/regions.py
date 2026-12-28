"""Geographic regions and coarse port areas used by the fleet analytics.

Everything here is pure Python (no numpy, no shapely) so it imports instantly and works
offline.  Polygons are coarse by design: they are used to bucket tanker positions into
trading regions, not to draw coastlines.  A polygon may happily cover land.

Conventions
-----------
* A polygon is a ``list[tuple[lat, lon]]`` in degrees, closed implicitly.
* Longitudes run -180..180.  Polygons that straddle the antimeridian (the Pacific) are
  written with longitudes *beyond* 180 (e.g. 290 == -70); :func:`point_in_polygon` tests
  both ``lon`` and ``lon + 360`` so callers never need to care.
* Regions are checked in the order they appear in :data:`REGIONS` — specific seas and gulfs
  first, open oceans last — so an overlap between a gulf and the ocean behind it resolves
  to the gulf.  :func:`region_of` relies on that ordering.
* Port areas are axis-aligned boxes ``(lat_min, lon_min, lat_max, lon_max)`` roughly 40–60 km
  across; big enough to catch the anchorage and the terminal, small enough not to swallow
  the whole gulf.
"""
from __future__ import annotations

from typing import Iterable

LatLon = tuple[float, float]
Polygon = list[LatLon]

# --------------------------------------------------------------------------------------
# Regions (ordered: specific first, oceans last)
# --------------------------------------------------------------------------------------
REGIONS: dict[str, Polygon] = {
    # Includes the Strait of Hormuz and the Gulf of Oman so Fujairah counts as Gulf trade.
    "Persian Gulf": [(30.6, 47.3), (30.6, 51.0), (27.6, 57.0), (26.6, 57.4), (26.2, 59.0),
                     (22.6, 59.0), (22.4, 56.6), (23.6, 51.5), (26.4, 48.6), (28.6, 47.3)],
    "Red Sea": [(30.2, 31.8), (30.2, 35.8), (27.6, 36.2), (20.5, 41.6), (12.3, 44.6), (11.6, 43.2),
                (14.8, 40.0), (20.0, 36.6), (23.8, 34.2), (27.2, 32.4)],
    "Black Sea": [(47.6, 27.0), (47.6, 42.2), (40.9, 42.2), (40.9, 28.4), (40.8, 27.0)],
    "Baltic": [(66.2, 9.5), (66.2, 30.5), (53.0, 30.5), (53.0, 9.5)],
    "North Sea": [(62.2, -4.2), (62.2, 9.4), (57.6, 9.4), (53.0, 9.4), (51.0, 4.6), (50.6, 1.0),
                  (55.2, -4.2)],
    "Mediterranean": [(35.4, -6.6), (37.2, -6.6), (43.2, 2.8), (46.6, 5.0), (46.6, 26.9), (40.8, 26.9),
                      (40.8, 36.6), (30.0, 36.6), (30.0, -6.6)],
    "Singapore/Malacca": [(8.2, 94.8), (8.2, 105.4), (-3.2, 105.4), (-3.2, 94.8)],
    "South China Sea": [(23.0, 105.4), (23.0, 117.0), (22.0, 122.2), (-3.2, 122.2), (-3.2, 105.4)],
    "East Asia": [(46.2, 117.0), (46.2, 146.5), (22.0, 146.5), (22.0, 122.2), (23.0, 117.0)],
    # Arabian Sea stops at 68E so the west-Indian import ports fall into "Indian Ocean"
    # (an IMPORT region), which is what the signal logic expects.
    "Arabian Sea": [(26.4, 59.0), (26.4, 68.0), (8.0, 68.0), (5.0, 60.0), (5.0, 50.0), (12.0, 50.0),
                    (15.0, 52.0), (22.4, 59.0)],
    # Northern edge follows the Bight of Benin coast (vertex at 7.2N 3.5E) so the Lagos and Lome
    # offshore lightering / STS zones count as West Africa.
    "West Africa": [(16.2, -20.0), (16.2, -14.0), (5.5, -1.0), (7.2, 3.5), (7.0, 9.8), (-10.2, 14.4),
                    (-10.2, -20.0)],
    # Reaches south to 17.8N so the Bay of Campeche export terminals (Dos Bocas, Cayo Arcas,
    # Coatzacoalcos/Pajaritos) are US Gulf, not open Atlantic.
    "US Gulf": [(31.2, -98.2), (31.2, -80.8), (24.2, -80.8), (18.6, -86.8), (17.8, -90.0), (17.8, -98.2)],
    # South-west corner follows the Central American isthmus (like North Atlantic) so the Pacific side of
    # the Panama Canal (Balboa anchorage) is Pacific, not Caribbean.
    "Caribbean": [(24.2, -88.4), (24.2, -58.0), (7.4, -58.0), (7.4, -77.0), (8.4, -77.0), (9.2, -80.4),
                  (16.0, -88.6), (18.6, -88.4)],
    "Indian Ocean": [(26.4, 40.0), (26.4, 100.0), (-40.0, 100.0), (-40.0, 40.0)],
    # West edge hugs the Central American isthmus so the eastern Pacific stays Pacific.
    "North Atlantic": [(70.0, -100.0), (70.0, 20.0), (0.0, 20.0), (0.0, -77.0), (8.4, -77.0),
                       (9.2, -80.4), (16.0, -88.6), (18.0, -97.0), (31.2, -98.2), (31.2, -100.0)],
    "South Atlantic": [(0.0, -70.0), (0.0, 20.0), (-60.0, 20.0), (-60.0, -70.0)],
    # Longitudes > 180 wrap: 290 == -70 (Chile).  Tested with lon and lon+360.
    "Pacific": [(66.0, 100.0), (66.0, 290.0), (-60.0, 290.0), (-60.0, 100.0)],
}

OCEAN_REGIONS: frozenset[str] = frozenset({"Indian Ocean", "North Atlantic", "South Atlantic", "Pacific"})
SPECIFIC_REGIONS: tuple[str, ...] = tuple(r for r in REGIONS if r not in OCEAN_REGIONS)

EXPORT_REGIONS: set[str] = {"Persian Gulf", "Red Sea", "West Africa", "US Gulf", "Caribbean", "North Sea",
                            "Baltic", "Black Sea"}
IMPORT_REGIONS: set[str] = {"East Asia", "Singapore/Malacca", "Mediterranean", "Indian Ocean"}

# --------------------------------------------------------------------------------------
# Ports: coarse boxes (lat_min, lon_min, lat_max, lon_max) and their trade role
# --------------------------------------------------------------------------------------
PortBox = tuple[float, float, float, float]


def _box(lat: float, lon: float, half_lat: float = 0.35, half_lon: float = 0.40) -> PortBox:
    return (lat - half_lat, lon - half_lon, lat + half_lat, lon + half_lon)


PORT_POLYGONS: dict[str, PortBox] = {
    # --- Middle East export terminals ---
    "Ras Tanura": _box(26.64, 50.16),
    "Fujairah": _box(25.15, 56.45, 0.45, 0.45),
    "Kharg": _box(29.23, 50.32),
    "Basra": _box(29.68, 48.80, 0.40, 0.45),
    "Yanbu": _box(24.02, 38.05),
    # --- West Africa ---
    "Bonny": _box(4.40, 7.15),
    "Escravos": _box(5.58, 5.18),
    # --- US Gulf ---
    "Houston": _box(29.55, -94.95, 0.40, 0.50),
    "Corpus Christi": _box(27.80, -97.30, 0.35, 0.45),
    "LOOP": _box(28.88, -90.03, 0.35, 0.40),
    "Dos Bocas": _box(18.45, -93.20, 0.35, 0.45),          # Pemex Maya crude export terminal, Bay of Campeche
    # --- Russia / Black Sea / Baltic ---
    "Primorsk": _box(60.35, 28.70),
    "Novorossiysk": _box(44.70, 37.80),
    # --- North Sea ---
    "Hound Point": _box(56.02, -3.35, 0.25, 0.40),
    "Sture": _box(60.62, 5.03, 0.25, 0.45),
    # --- Caribbean ---
    "Jose": _box(10.10, -64.70),
    # --- Asia ---
    "Singapore": _box(1.25, 103.85, 0.30, 0.45),
    "Ningbo": _box(29.95, 122.00, 0.40, 0.55),
    "Qingdao": _box(36.05, 120.30),
    "Yeosu": _box(34.75, 127.70),
    "Chiba": _box(35.55, 140.05),
    "Jamnagar/Sikka": _box(22.45, 69.80, 0.35, 0.45),
    # --- Europe import ---
    "Rotterdam": _box(51.95, 4.10, 0.30, 0.50),
    "Fos": _box(43.38, 4.90, 0.25, 0.40),
    "Trieste": _box(45.65, 13.75, 0.25, 0.35),
    "Augusta": _box(37.20, 15.20, 0.25, 0.30),
}

PortRole = str  # "export" | "import" | "both"
PORT_ROLES: dict[str, PortRole] = {
    "Ras Tanura": "export", "Fujairah": "both", "Kharg": "export", "Basra": "export", "Yanbu": "export",
    "Bonny": "export", "Escravos": "export",
    "Houston": "both", "Corpus Christi": "export", "LOOP": "both", "Dos Bocas": "export",
    "Primorsk": "export", "Novorossiysk": "export", "Hound Point": "export", "Sture": "export",
    "Jose": "export",
    "Singapore": "both", "Ningbo": "import", "Qingdao": "import", "Yeosu": "import", "Chiba": "import",
    "Jamnagar/Sikka": "import",
    "Rotterdam": "import", "Fos": "import", "Trieste": "import", "Augusta": "import",
}
assert set(PORT_ROLES) == set(PORT_POLYGONS), "every port needs a role"


# --------------------------------------------------------------------------------------
# Geometry
# --------------------------------------------------------------------------------------
def _ray_cast(lat: float, lon: float, poly: Iterable[LatLon]) -> bool:
    """Classic even-odd ray casting in (lon, lat) space.  Boundary points count as inside."""
    inside = False
    pts = list(poly)
    n = len(pts)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        lat_i, lon_i = pts[i]
        lat_j, lon_j = pts[j]
        # Does the horizontal ray from (lon, lat) eastward cross edge (i, j)?
        if (lat_i > lat) != (lat_j > lat):
            x_cross = lon_i + (lat - lat_i) * (lon_j - lon_i) / (lat_j - lat_i)
            if lon <= x_cross:
                inside = not inside
        j = i
    return inside


def point_in_polygon(lat: float, lon: float, poly: Iterable[LatLon]) -> bool:
    """True if (lat, lon) lies inside ``poly``.

    Longitude is normalised to -180..180 and then tested both as-is and shifted by +360 so
    polygons written across the antimeridian (longitudes > 180) work transparently.
    """
    pts = list(poly)
    lon = ((lon + 180.0) % 360.0) - 180.0
    return _ray_cast(lat, lon, pts) or _ray_cast(lat, lon + 360.0, pts)


def region_of(lat: float, lon: float) -> str | None:
    """Name of the first region (specific seas before oceans) containing the point, else None."""
    for name in SPECIFIC_REGIONS:
        if point_in_polygon(lat, lon, REGIONS[name]):
            return name
    for name in OCEAN_REGIONS_ORDERED:
        if point_in_polygon(lat, lon, REGIONS[name]):
            return name
    return None


OCEAN_REGIONS_ORDERED: tuple[str, ...] = tuple(r for r in REGIONS if r in OCEAN_REGIONS)


def in_box(lat: float, lon: float, box: PortBox) -> bool:
    lat_min, lon_min, lat_max, lon_max = box
    return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def port_of(lat: float, lon: float) -> str | None:
    """Name of the coarse port area containing the point, or None if at sea."""
    for name, box in PORT_POLYGONS.items():
        if in_box(lat, lon, box):
            return name
    return None


def port_role(name: str | None) -> PortRole | None:
    """'export', 'import' or 'both' for a port name; None for unknown/None."""
    return PORT_ROLES.get(name) if name else None


def is_export_region(name: str | None) -> bool:
    return name in EXPORT_REGIONS


def is_import_region(name: str | None) -> bool:
    return name in IMPORT_REGIONS


def region_centroid(name: str) -> LatLon:
    """Simple vertex-average centroid (good enough for labelling a map)."""
    poly = REGIONS[name]
    lat = sum(p[0] for p in poly) / len(poly)
    lon = sum(((p[1] + 180.0) % 360.0) - 180.0 for p in poly) / len(poly)
    return (lat, lon)


__all__ = [
    "REGIONS", "OCEAN_REGIONS", "SPECIFIC_REGIONS", "EXPORT_REGIONS", "IMPORT_REGIONS",
    "PORT_POLYGONS", "PORT_ROLES", "point_in_polygon", "region_of", "port_of", "port_role",
    "in_box", "is_export_region", "is_import_region", "region_centroid",
]
