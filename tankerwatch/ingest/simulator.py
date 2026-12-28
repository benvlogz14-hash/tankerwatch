"""Offline world simulator: a synthetic global tanker fleet, aircraft and oil prices.

This connector is the engine that makes TankerWatch usable with no internet and no API
keys.  It generates a deterministic fleet (``random.Random(seed)``), drives every ship
through a realistic voyage state machine (load -> laden transit -> discharge -> ballast
transit, with anchoring, floating storage and manually-entered AIS draught that is often
late or never updated), routes ships around continents through a hand-built graph of sea
waypoints (Hormuz, Bab el Mandeb, Suez, Gibraltar, Cape of Good Hope, Malacca, Panama,
Cape Horn ...), flies aircraft between ~30 world airports, and synthesises CL=F / BZ=F /
USO / BNO prices that are weakly anti-correlated (with a 3-7 day lag) with the total
laden tonnage at sea (the ETF proxies track real levels: USO ~ 1.1 x WTI since the 2020 reverse
split, BNO ~ 0.42 x Brent, so WTI 70 -> USO ~77 and Brent 75 -> BNO ~31).

On first start it back-fills 60 days of coarse history (one position per ship every six
simulated hours, daily prices, daily aircraft counts and daily per-region fleet statistics
from the true fleet state) so analytics, the signal and backtests have data immediately, then continues live from "now" at ``speed_factor`` simulated minutes
per real second. While it runs it drives the process-wide simulated clock
(``tankerwatch.models.set_clock_offset``) so every module's ``utcnow()`` agrees with the
timestamps it emits.

Public surface (see SPEC addendum): ``SimulatorConnector`` (name ``'simulator'``, kind
``'sim'``), ``CONNECTOR_CLASS``, plus ``SimShip``, ``SimAircraft``, ``Port``,
``VoyageState``, ``PriceModel`` and the ``PORTS`` / ``WAYPOINTS`` / ``AIRPORTS`` tables.
"""
from __future__ import annotations

import asyncio
import heapq
import logging
import math
import random
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from typing import Any, Iterable, Optional

from ..bus import bus
from ..config import settings
from ..db import Database, get_db
from ..models import (Aircraft, Position, PricePoint, RegionStats, VesselClass, VesselStatic, end_of_day, realnow,
                      set_clock_offset, utcnow)
from .base import Connector

log = logging.getLogger("tankerwatch.ingest.simulator")

BACKFILL_FLAG_KEY = "sim:backfill_in_progress"


async def _upsert_many(db: Database, statics: list[VesselStatic]) -> None:
    """One executemany + commit for a batch of statics (falls back to per-row upserts on an old Database)."""
    if not statics:
        return
    fn = getattr(db, "upsert_vessels", None)
    if fn is not None:
        await fn(statics)
        return
    for st in statics:
        await db.upsert_vessel(st)


# --------------------------------------------------------------------------------------
# Static tables
# --------------------------------------------------------------------------------------

#: Approximate tanker class dimensions.  Kept local on purpose: ``ingest/vessel_specs.py``
#: is written by another implementer in parallel; the numbers match the SPEC class table.
SIM_CLASS_TABLE: dict[VesselClass, dict[str, float]] = {
    VesselClass.VLCC:    {"length_m": 330.0, "beam_m": 60.0, "design_draught_m": 22.0, "dwt_t": 300_000.0, "share": 0.18},
    VesselClass.SUEZMAX: {"length_m": 274.0, "beam_m": 48.0, "design_draught_m": 17.0, "dwt_t": 157_000.0, "share": 0.20},
    VesselClass.AFRAMAX: {"length_m": 245.0, "beam_m": 42.0, "design_draught_m": 14.5, "dwt_t": 110_000.0, "share": 0.30},
    VesselClass.LR2:     {"length_m": 243.0, "beam_m": 42.0, "design_draught_m": 14.8, "dwt_t": 105_000.0, "share": 0.10},
    VesselClass.LR1:     {"length_m": 228.0, "beam_m": 32.2, "design_draught_m": 13.0, "dwt_t": 75_000.0,  "share": 0.07},
    VesselClass.MR:      {"length_m": 183.0, "beam_m": 32.2, "design_draught_m": 12.0, "dwt_t": 50_000.0,  "share": 0.12},
    VesselClass.HANDY:   {"length_m": 150.0, "beam_m": 27.0, "design_draught_m": 10.0, "dwt_t": 35_000.0,  "share": 0.03},
}

#: Maritime Identification Digits -> ISO flag used for MMSI generation.
MID_FLAGS: list[tuple[int, str]] = [
    (538, "MH"), (636, "LR"), (371, "PA"), (477, "HK"), (311, "BS"), (248, "MT"), (256, "MT"), (219, "DK"), (258, "NO"),
]

NAME_PREFIXES = [
    "NORDIC", "GULF", "ATLANTIC", "PACIFIC", "OCEAN", "STENA", "FRONT", "MARAN", "OLYMPIC", "DELTA", "EAGLE", "NAVE",
    "MINERVA", "ALMI", "SONANGOL", "DHT", "EURONAV", "NEW", "GENER8", "BRITISH", "SEAWAYS", "ADVANTAGE", "CAPE",
    "ARCTIC", "SOUTHERN", "EASTERN", "WESTERN", "GREAT", "SILVER", "GOLDEN", "CRYSTAL", "ROYAL", "GRAND", "NORTHERN",
    "AEGEAN", "IONIAN", "BALTIC", "CASPIAN", "ARABIAN", "PERSIAN", "INDIAN", "ASIAN", "AFRICAN", "AMERICAN", "ANDES",
]
NAME_SUFFIXES = [
    "AURORA", "HORIZON", "SPIRIT", "PRIDE", "GLORY", "STAR", "SUN", "MOON", "VOYAGER", "PIONEER", "EXPLORER", "NAVIGATOR",
    "MARINER", "TRADER", "CHAMPION", "LEGEND", "LEADER", "LIBERTY", "VICTORY", "HARMONY", "UNITY", "PROGRESS", "FORTUNE",
    "TREASURE", "DIAMOND", "EMERALD", "SAPPHIRE", "PEARL", "JEWEL", "CROWN", "EAGLE", "FALCON", "HAWK", "CONDOR",
    "ALBATROSS", "DOLPHIN", "ORCA", "TITAN", "ATLAS", "ORION", "PEGASUS", "PHOENIX", "ZENITH", "SUMMIT", "APEX",
    "ENERGY", "POWER", "CHALLENGER", "ENDEAVOUR", "DISCOVERY", "ENTERPRISE", "ODYSSEY", "LEGACY", "HERITAGE", "VISION",
]


@dataclass(frozen=True)
class Port:
    """A terminal or an offshore storage anchorage.  ``role`` is export / import / both / storage."""

    name: str
    lat: float
    lon: float
    role: str
    node: str          # entry waypoint in :data:`WAYPOINTS`
    region: str = ""


#: Sea waypoints.  Coordinates are deliberately coarse - the goal is tracks that avoid land
#: at world-map zoom, not nautical-chart accuracy.
WAYPOINTS: dict[str, tuple[float, float]] = {
    # Middle East / Indian Ocean
    "PERSIAN_GULF": (26.3, 52.3), "HORMUZ": (26.4, 56.7), "GULF_OF_OMAN": (24.2, 59.5), "ARABIAN_SEA": (16.0, 62.0),
    "SOCOTRA": (12.8, 52.0), "BAB_EL_MANDEB": (12.6, 43.4), "RED_SEA_MID": (20.5, 38.3), "GULF_OF_SUEZ": (28.5, 33.2),
    "PORT_SAID": (31.5, 32.3), "INDIA_W": (19.0, 69.5), "LAKSHADWEEP": (10.0, 73.5), "SRI_LANKA_S": (5.5, 80.8),
    "INDIAN_MID": (-2.0, 72.0), "MADAGASCAR_N": (-11.0, 52.0), "MOZAMBIQUE_S": (-27.0, 38.0), "AGULHAS_E": (-34.5, 28.0),
    # Mediterranean / Black Sea
    "MED_E": (33.8, 27.0), "AEGEAN_S": (36.2, 25.0), "DARDANELLES": (40.0, 26.0), "MARMARA": (40.8, 28.5),
    "BOSPORUS": (41.4, 29.2), "BLACK_SEA": (43.6, 34.0), "MED_C": (36.4, 15.5), "ADRIATIC_S": (40.5, 18.8),
    "ADRIATIC_N": (44.5, 13.5), "SARDINIA_S": (38.3, 8.8), "GULF_OF_LION": (42.6, 4.6), "MED_W": (37.3, 1.0),
    "ALBORAN": (36.2, -3.5), "GIBRALTAR": (35.95, -5.7), "CADIZ": (36.3, -8.0),
    # Atlantic Europe / North Sea / Baltic
    "ATL_IBERIA": (40.5, -10.5), "FINISTERRE": (43.5, -10.0), "BISCAY": (47.5, -7.0), "USHANT": (48.8, -5.8),
    "CHANNEL_MID": (50.1, -1.5), "DOVER": (51.1, 1.7), "NORTH_SEA_S": (52.3, 3.2), "NORTH_SEA_MID": (55.5, 2.5),
    "NORTH_SEA_N": (58.5, 1.5), "FORTH_APPROACH": (56.1, -2.4), "SKAGERRAK": (57.9, 9.0), "KATTEGAT": (56.6, 11.8),
    "ORESUND_S": (55.3, 12.9), "BALTIC_S": (55.2, 15.5), "BALTIC_MID": (57.5, 19.5), "GULF_OF_FINLAND": (59.7, 25.0),
    # Atlantic Africa
    "CANARIES": (27.5, -16.5), "CAPE_VERDE": (15.5, -22.0), "GULF_OF_GUINEA_W": (3.0, -2.0), "GULF_OF_GUINEA": (2.8, 5.0),
    "ANGOLA_OFF": (-10.0, 8.5), "NAMIBIA_OFF": (-25.0, 10.0), "CAPE_OF_GOOD_HOPE": (-35.8, 18.6),
    # Asia Pacific
    "BAY_OF_BENGAL_S": (6.0, 90.0), "MALACCA_N": (6.2, 96.5), "MALACCA": (3.0, 100.8), "SINGAPORE_STRAIT": (1.15, 103.9),
    "SINGAPORE_OPL": (1.05, 104.7), "SCS_S": (5.5, 108.0), "SCS_MID": (12.0, 112.0), "SCS_N": (19.0, 116.0),
    "TAIWAN_S": (21.5, 120.0), "TAIWAN_STRAIT": (25.0, 120.5), "ECS": (28.0, 123.5), "ECS_N": (30.5, 123.5),
    "YELLOW_SEA_S": (33.5, 123.0), "YELLOW_SEA": (35.5, 122.0), "KOREA_S": (33.6, 127.0), "JAPAN_S": (33.2, 134.0),
    "IZU": (34.2, 139.0), "TOKYO_BAY": (35.3, 139.8), "PACIFIC_W": (18.0, 145.0), "PAC_WEST_MID": (14.0, 165.0),
    "PAC_CENTRAL": (10.0, -150.0), "PAC_E": (6.0, -100.0),
    # Americas
    "PANAMA_CARIB": (9.5, -79.7), "PANAMA_PAC": (8.6, -79.4), "GOM_C": (26.5, -91.5), "GOM_HOUSTON_APP": (28.8, -94.5),
    "GOM_CORPUS_APP": (27.6, -96.6), "GOM_STORAGE": (28.0, -93.2), "YUCATAN": (22.0, -86.0), "CARIBBEAN_W": (16.0, -78.0),
    "CARIBBEAN_E": (13.5, -66.5), "JOSE_APP": (10.6, -64.7), "FLORIDA_STRAITS": (24.0, -81.3), "ATL_BAHAMAS": (27.5, -76.5),
    "ATL_MID_N": (33.0, -55.0), "AZORES": (38.0, -30.0), "MONA_PASSAGE": (18.2, -68.0), "ATL_CARIB_E": (17.0, -58.0),
    "BRAZIL_NE": (-5.0, -33.0), "BRAZIL_SE": (-24.0, -42.0), "ATL_S_MID": (-36.0, -20.0), "CAPE_HORN": (-56.8, -67.0),
    "CHILE_OFF": (-35.0, -75.0),
}

#: Undirected edges of the sea graph (weights = great-circle distance).
EDGES: list[tuple[str, str]] = [
    # Gulf -> Arabian Sea
    ("PERSIAN_GULF", "HORMUZ"), ("HORMUZ", "GULF_OF_OMAN"), ("GULF_OF_OMAN", "ARABIAN_SEA"),
    # Arabian Sea -> Red Sea -> Suez -> Med
    ("ARABIAN_SEA", "SOCOTRA"), ("SOCOTRA", "BAB_EL_MANDEB"), ("BAB_EL_MANDEB", "RED_SEA_MID"), ("RED_SEA_MID", "GULF_OF_SUEZ"),
    ("GULF_OF_SUEZ", "PORT_SAID"), ("PORT_SAID", "MED_E"),
    # Arabian Sea -> India -> Malacca -> Far East
    ("ARABIAN_SEA", "INDIA_W"), ("INDIA_W", "LAKSHADWEEP"), ("ARABIAN_SEA", "LAKSHADWEEP"), ("LAKSHADWEEP", "SRI_LANKA_S"),
    ("SRI_LANKA_S", "BAY_OF_BENGAL_S"), ("BAY_OF_BENGAL_S", "MALACCA_N"), ("MALACCA_N", "MALACCA"), ("MALACCA", "SINGAPORE_STRAIT"),
    ("SINGAPORE_STRAIT", "SINGAPORE_OPL"), ("SINGAPORE_OPL", "SCS_S"), ("SCS_S", "SCS_MID"), ("SCS_MID", "SCS_N"), ("SCS_N", "TAIWAN_S"),
    ("TAIWAN_S", "TAIWAN_STRAIT"), ("TAIWAN_STRAIT", "ECS"), ("ECS", "ECS_N"), ("ECS_N", "YELLOW_SEA_S"), ("YELLOW_SEA_S", "YELLOW_SEA"),
    ("ECS", "KOREA_S"), ("KOREA_S", "JAPAN_S"), ("JAPAN_S", "IZU"), ("IZU", "TOKYO_BAY"), ("TAIWAN_S", "PACIFIC_W"), ("PACIFIC_W", "IZU"),
    # Indian Ocean <-> Cape
    ("SOCOTRA", "MADAGASCAR_N"), ("LAKSHADWEEP", "INDIAN_MID"), ("SRI_LANKA_S", "INDIAN_MID"), ("INDIAN_MID", "MADAGASCAR_N"),
    ("MADAGASCAR_N", "MOZAMBIQUE_S"), ("MOZAMBIQUE_S", "AGULHAS_E"), ("AGULHAS_E", "CAPE_OF_GOOD_HOPE"),
    # Cape <-> West Africa <-> Europe
    ("CAPE_OF_GOOD_HOPE", "NAMIBIA_OFF"), ("NAMIBIA_OFF", "ANGOLA_OFF"), ("ANGOLA_OFF", "GULF_OF_GUINEA"), ("GULF_OF_GUINEA", "GULF_OF_GUINEA_W"),
    ("GULF_OF_GUINEA_W", "CAPE_VERDE"), ("CAPE_VERDE", "CANARIES"), ("CANARIES", "CADIZ"), ("CADIZ", "GIBRALTAR"), ("GIBRALTAR", "ALBORAN"),
    ("ALBORAN", "MED_W"), ("MED_W", "SARDINIA_S"), ("SARDINIA_S", "MED_C"), ("MED_C", "MED_E"), ("SARDINIA_S", "GULF_OF_LION"),
    ("MED_C", "ADRIATIC_S"), ("ADRIATIC_S", "ADRIATIC_N"), ("MED_E", "AEGEAN_S"), ("AEGEAN_S", "DARDANELLES"), ("DARDANELLES", "MARMARA"),
    ("MARMARA", "BOSPORUS"), ("BOSPORUS", "BLACK_SEA"),
    # Atlantic Europe / North Sea / Baltic
    ("CADIZ", "ATL_IBERIA"), ("ATL_IBERIA", "FINISTERRE"), ("FINISTERRE", "BISCAY"), ("BISCAY", "USHANT"), ("USHANT", "CHANNEL_MID"),
    ("CHANNEL_MID", "DOVER"), ("DOVER", "NORTH_SEA_S"), ("NORTH_SEA_S", "NORTH_SEA_MID"), ("NORTH_SEA_MID", "NORTH_SEA_N"),
    ("NORTH_SEA_MID", "FORTH_APPROACH"), ("NORTH_SEA_MID", "SKAGERRAK"), ("SKAGERRAK", "KATTEGAT"), ("KATTEGAT", "ORESUND_S"),
    ("ORESUND_S", "BALTIC_S"), ("BALTIC_S", "BALTIC_MID"), ("BALTIC_MID", "GULF_OF_FINLAND"),
    # Americas
    ("GOM_C", "GOM_HOUSTON_APP"), ("GOM_C", "GOM_CORPUS_APP"), ("GOM_C", "GOM_STORAGE"), ("GOM_C", "YUCATAN"), ("YUCATAN", "CARIBBEAN_W"),
    ("CARIBBEAN_W", "PANAMA_CARIB"), ("PANAMA_CARIB", "PANAMA_PAC"), ("PANAMA_PAC", "PAC_E"), ("PAC_E", "PAC_CENTRAL"),
    ("PAC_CENTRAL", "PAC_WEST_MID"), ("PAC_WEST_MID", "PACIFIC_W"), ("CARIBBEAN_W", "CARIBBEAN_E"), ("CARIBBEAN_E", "JOSE_APP"),
    ("CARIBBEAN_E", "MONA_PASSAGE"), ("MONA_PASSAGE", "ATL_CARIB_E"), ("ATL_CARIB_E", "AZORES"), ("ATL_CARIB_E", "CAPE_VERDE"),
    ("GOM_C", "FLORIDA_STRAITS"), ("FLORIDA_STRAITS", "ATL_BAHAMAS"), ("ATL_BAHAMAS", "ATL_MID_N"), ("ATL_MID_N", "AZORES"),
    ("ATL_BAHAMAS", "ATL_CARIB_E"), ("AZORES", "ATL_IBERIA"), ("AZORES", "CADIZ"), ("AZORES", "USHANT"), ("ATL_MID_N", "USHANT"),
    ("ATL_CARIB_E", "BRAZIL_NE"), ("BRAZIL_NE", "CAPE_VERDE"), ("BRAZIL_NE", "GULF_OF_GUINEA_W"), ("BRAZIL_NE", "BRAZIL_SE"),
    ("BRAZIL_SE", "ATL_S_MID"), ("ATL_S_MID", "CAPE_OF_GOOD_HOPE"), ("ATL_S_MID", "CAPE_HORN"), ("CAPE_HORN", "CHILE_OFF"),
    ("CHILE_OFF", "PAC_E"),
]

PORTS: list[Port] = [
    Port("Ras Tanura", 26.64, 50.16, "export", "PERSIAN_GULF", "Persian Gulf"),
    Port("Kharg Island", 29.23, 50.32, "export", "PERSIAN_GULF", "Persian Gulf"),
    Port("Basra", 29.68, 48.80, "export", "PERSIAN_GULF", "Persian Gulf"),
    Port("Fujairah", 25.15, 56.40, "export", "GULF_OF_OMAN", "Persian Gulf"),
    Port("Yanbu", 23.95, 38.20, "export", "RED_SEA_MID", "Red Sea"),
    Port("Bonny", 4.40, 7.15, "export", "GULF_OF_GUINEA", "West Africa"),
    Port("Escravos", 5.58, 5.15, "export", "GULF_OF_GUINEA", "West Africa"),
    Port("Houston", 29.35, -94.72, "both", "GOM_HOUSTON_APP", "US Gulf"),
    Port("Corpus Christi", 27.80, -97.05, "export", "GOM_CORPUS_APP", "US Gulf"),
    Port("Primorsk", 60.30, 28.65, "export", "GULF_OF_FINLAND", "Baltic"),
    Port("Novorossiysk", 44.70, 37.80, "export", "BLACK_SEA", "Black Sea"),
    Port("Sture", 60.62, 4.85, "export", "NORTH_SEA_N", "North Sea"),
    Port("Hound Point", 56.00, -3.35, "export", "FORTH_APPROACH", "North Sea"),
    Port("Jose", 10.10, -64.75, "export", "JOSE_APP", "Caribbean"),
    Port("Singapore", 1.25, 103.80, "import", "SINGAPORE_STRAIT", "Singapore"),
    Port("Ningbo", 29.90, 122.15, "import", "ECS_N", "China"),
    Port("Qingdao", 36.05, 120.35, "import", "YELLOW_SEA", "China"),
    Port("Yeosu", 34.72, 127.75, "import", "KOREA_S", "Korea"),
    Port("Chiba", 35.55, 140.05, "import", "TOKYO_BAY", "Japan"),
    Port("Jamnagar", 22.45, 69.75, "import", "INDIA_W", "India"),
    Port("Sikka", 22.42, 69.85, "import", "INDIA_W", "India"),
    Port("Rotterdam", 51.95, 4.05, "import", "NORTH_SEA_S", "North Sea"),
    Port("Fos", 43.38, 4.88, "import", "GULF_OF_LION", "Med"),
    Port("Trieste", 45.62, 13.75, "import", "ADRIATIC_N", "Med"),
    Port("Augusta", 37.20, 15.25, "import", "MED_C", "Med"),
]

#: Offshore anchorages where laden tankers sit as floating storage.
STORAGE_SPOTS: list[Port] = [
    Port("Singapore OPL", 1.05, 104.70, "storage", "SINGAPORE_OPL", "Singapore"),
    Port("Fujairah OPL", 25.00, 56.95, "storage", "GULF_OF_OMAN", "Persian Gulf"),
    Port("Gulf of Mexico OPL", 28.00, -93.20, "storage", "GOM_STORAGE", "US Gulf"),
]

#: (IATA, lat, lon) of ~30 busy airports used by the aircraft simulation.
AIRPORTS: list[tuple[str, float, float]] = [
    ("JFK", 40.64, -73.78), ("LAX", 33.94, -118.41), ("ORD", 41.98, -87.90), ("DFW", 32.90, -97.04), ("ATL", 33.64, -84.43),
    ("YYZ", 43.68, -79.63), ("MEX", 19.44, -99.07), ("GRU", -23.43, -46.47), ("EZE", -34.82, -58.54), ("LHR", 51.47, -0.46),
    ("CDG", 49.01, 2.55), ("FRA", 50.03, 8.57), ("AMS", 52.31, 4.76), ("MAD", 40.47, -3.56), ("FCO", 41.80, 12.25),
    ("IST", 41.26, 28.74), ("SVO", 55.97, 37.41), ("DXB", 25.25, 55.36), ("DOH", 25.27, 51.61), ("JNB", -26.14, 28.25),
    ("LOS", 6.58, 3.32), ("CAI", 30.12, 31.41), ("DEL", 28.56, 77.10), ("BOM", 19.09, 72.87), ("SIN", 1.36, 103.99),
    ("BKK", 13.69, 100.75), ("HKG", 22.31, 113.91), ("PVG", 31.14, 121.81), ("PEK", 40.08, 116.58), ("NRT", 35.77, 140.39),
    ("ICN", 37.46, 126.44), ("SYD", -33.95, 151.18),
]
AIRLINE_CODES = ["UAL", "DAL", "AAL", "BAW", "AFR", "DLH", "KLM", "UAE", "QTR", "SIA", "CPA", "CES", "JAL", "KAL", "QFA",
                 "THY", "AFL", "ETH", "SAA", "LAN", "ACA", "IBE", "SWR", "ANA", "AIC"]

# Panama is closed to anything bigger than an Aframax; a laden VLCC cannot transit Suez.
PANAMA_NODES = frozenset({"PANAMA_CARIB", "PANAMA_PAC"})
SUEZ_NODES = frozenset({"GULF_OF_SUEZ", "PORT_SAID"})
NO_PANAMA_CLASSES = {VesselClass.VLCC, VesselClass.SUEZMAX}

# --------------------------------------------------------------------------------------
# Geometry helpers (nautical miles, degrees)
# --------------------------------------------------------------------------------------

EARTH_RADIUS_NM = 3440.065


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in nautical miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_NM * math.asin(min(1.0, math.sqrt(a)))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Initial great-circle bearing from point 1 to point 2, 0..360."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def destination_point(lat: float, lon: float, brg: float, dist_nm: float) -> tuple[float, float]:
    """Point reached travelling ``dist_nm`` along ``brg`` from (lat, lon). Longitude wraps to -180..180."""
    d = dist_nm / EARTH_RADIUS_NM
    p1, l1, b = math.radians(lat), math.radians(lon), math.radians(brg)
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    lon2 = (math.degrees(l2) + 540.0) % 360.0 - 180.0
    return math.degrees(p2), lon2


def imo_check_digit(six: int) -> int:
    """IMO number check digit: sum of digits weighted 7..2, modulo 10."""
    s = sum(int(c) * w for c, w in zip(f"{six:06d}", (7, 6, 5, 4, 3, 2)))
    return s % 10


# --------------------------------------------------------------------------------------
# Routing over the waypoint graph
# --------------------------------------------------------------------------------------


class SeaGraph:
    """Dijkstra shortest paths over :data:`WAYPOINTS`/:data:`EDGES` with optional blocked nodes."""

    def __init__(self) -> None:
        self.adj: dict[str, list[tuple[str, float]]] = {n: [] for n in WAYPOINTS}
        for a, b in EDGES:
            d = haversine_nm(*WAYPOINTS[a], *WAYPOINTS[b])
            self.adj[a].append((b, d))
            self.adj[b].append((a, d))
        self._cache: dict[tuple[str, str, frozenset[str]], list[str]] = {}

    def path(self, src: str, dst: str, blocked: frozenset[str] = frozenset()) -> list[str]:
        """Node names from ``src`` to ``dst`` inclusive (empty if unreachable)."""
        key = (src, dst, blocked)
        if key in self._cache:
            return list(self._cache[key])
        dist = {src: 0.0}
        prev: dict[str, str] = {}
        heap = [(0.0, src)]
        while heap:
            d, n = heapq.heappop(heap)
            if n == dst:
                break
            if d > dist.get(n, math.inf):
                continue
            for m, w in self.adj[n]:
                if m in blocked and m != dst:
                    continue
                nd = d + w
                if nd < dist.get(m, math.inf):
                    dist[m] = nd
                    prev[m] = n
                    heapq.heappush(heap, (nd, m))
        if dst not in dist:
            self._cache[key] = []
            return []
        out = [dst]
        while out[-1] != src:
            out.append(prev[out[-1]])
        out.reverse()
        self._cache[key] = out
        return list(out)

    def route(self, origin: Port, dest: Port, blocked: frozenset[str] = frozenset()) -> list[tuple[float, float]]:
        """Lat/lon polyline from ``origin`` to ``dest`` (excluding the origin point, including the destination)."""
        nodes = self.path(origin.node, dest.node, blocked)
        if not nodes:  # fall back to an unrestricted path, then to a straight line
            nodes = self.path(origin.node, dest.node) or [origin.node, dest.node]
        pts = [WAYPOINTS[n] for n in nodes]
        pts.append((dest.lat, dest.lon))
        return pts


SEA_GRAPH = SeaGraph()


def route_length_nm(start: tuple[float, float], pts: list[tuple[float, float]]) -> float:
    total = 0.0
    prev = start
    for p in pts:
        total += haversine_nm(prev[0], prev[1], p[0], p[1])
        prev = p
    return total


# --------------------------------------------------------------------------------------
# Simulation entities
# --------------------------------------------------------------------------------------


class VoyageState(str, Enum):
    LOADING = "LOADING"
    LADEN_TRANSIT = "LADEN_TRANSIT"
    DISCHARGING = "DISCHARGING"
    BALLAST_TRANSIT = "BALLAST_TRANSIT"
    FLOATING_STORAGE = "FLOATING_STORAGE"
    ANCHORED_WAITING = "ANCHORED_WAITING"


NAV_UNDERWAY, NAV_ANCHORED, NAV_MOORED = 0, 1, 5


@dataclass
class SimShip:
    """One simulated tanker: identity, physical dimensions and live voyage state."""

    static: VesselStatic
    vclass: VesselClass
    design_draught: float
    dwt: float
    lat: float
    lon: float
    state: VoyageState
    speed_laden: float
    speed_ballast: float
    laden_ratio: float
    ballast_ratio: float
    true_draught: float
    reported_draught: float
    report_mode: str                     # 'prompt' | 'late' | 'never'
    report_lag_h: float = 0.0
    sog: float = 0.0
    cog: float = 0.0
    heading: float = 0.0
    nav_status: int = NAV_UNDERWAY
    weather: float = 1.0
    hours_left: float = 0.0
    hours_total: float = 1.0
    after_wait: Optional[VoyageState] = None
    route: list[tuple[float, float]] = field(default_factory=list)
    origin_port: Optional[Port] = None
    dest_port: Optional[Port] = None
    is_storage_player: bool = False
    pending_draught: Optional[tuple[datetime, float]] = None
    static_dirty: bool = True
    voyages: int = 0
    transitions: list[tuple[datetime, VoyageState]] = field(default_factory=list)

    @property
    def mmsi(self) -> int:
        return self.static.mmsi

    @property
    def laden_fraction(self) -> float:
        """True laden fraction from the *actual* draught (what the analytics try to recover)."""
        lo, hi = 0.42 * self.design_draught, self.design_draught
        return max(0.0, min(1.0, (self.true_draught - lo) / (hi - lo)))

    @property
    def cargo_tonnes(self) -> float:
        return self.dwt * 0.97 * self.laden_fraction

    def position(self, ts: datetime) -> Position:
        return Position(mmsi=self.mmsi, ts=ts, lat=round(self.lat, 5), lon=round(self.lon, 5), sog_kn=round(self.sog, 1),
                        cog_deg=round(self.cog, 1), heading_deg=round(self.heading, 0), nav_status=self.nav_status,
                        draught_m=round(self.reported_draught, 1), source="simulator")


@dataclass
class SimAircraft:
    """One simulated airliner flying great circles between :data:`AIRPORTS`."""

    icao24: str
    callsign: str
    origin: tuple[str, float, float]
    dest: tuple[str, float, float]
    lat: float
    lon: float
    alt_m: float
    speed_ms: float
    heading: float = 0.0
    on_ground: bool = False
    ground_hours_left: float = 0.0

    def model(self, ts: datetime) -> Aircraft:
        return Aircraft(icao24=self.icao24, callsign=self.callsign, ts=ts, lat=round(self.lat, 4), lon=round(self.lon, 4),
                        alt_m=0.0 if self.on_ground else round(self.alt_m), velocity_ms=0.0 if self.on_ground else round(self.speed_ms, 1),
                        heading_deg=round(self.heading), on_ground=self.on_ground, source="simulator")


#: ``PricePoint.source`` tags. Daily and intraday bars share the ``prices`` table, so the bar size rides on the
#: source suffix (``<feed>:<size>``, like the prices connector's ``yahoo:1d`` / ``yahoo:5m``): analytics that only
#: want finished days filter on ``:1d``; anything that asks "is this simulated?" must use ``source.startswith("simulator")``
#: (positions and aircraft keep the bare ``"simulator"``).
PRICE_SOURCE_DAILY = "simulator:1d"
PRICE_SOURCE_TICK = "simulator:tick"

#: ETF proxy ratios used by :class:`PriceModel` (and mirrored by ``research.sweeps.USO_PER_WTI``). Real USO trades
#: near 1.1 x WTI since its 2020 reverse split (WTI 70 -> USO ~77); BNO near 0.42 x Brent (Brent 75 -> BNO ~31).
USO_PER_WTI = 1.1
BNO_PER_BRENT = 0.42


def is_simulated(source: Optional[str]) -> bool:
    """True for every synthetic price tag: ours (``simulator``, ``simulator:1d``, ``simulator:tick``) and the
    Markets module's ``SimEquityFeed`` (``sim:1d``, ``sim:5m``). Both sides test ``startswith('sim')``."""
    return str(source or "").startswith("sim")


class PriceModel:
    """Synthetic oil prices.

    WTI (``CL=F``) follows a ~2 %/day random walk whose drift is pushed *down* when the
    lagged (3-7 day) total laden tonnage at sea is above its recent average and *up* when
    below - i.e. more supply on water => weaker prices.  Brent = WTI + 3..5 USD; the ETF proxies
    use the post-2020 real-world ratios ``USO ~ 1.1 x WTI`` (WTI 70 -> USO ~77) and ``BNO ~ 0.42 x
    Brent`` (Brent 75 -> BNO ~31) - the old ``CL/9`` put USO near 8 USD. A gentle mean reversion
    keeps multi-month runs in a plausible band.
    """

    SYMBOLS = ("CL=F", "BZ=F", "USO", "BNO")

    def __init__(self, rng: random.Random, start_wti: float = 72.0) -> None:
        self.rng = rng
        self.wti = start_wti * rng.uniform(0.9, 1.1)
        self.spread = rng.uniform(3.4, 4.6)
        self.anchor = self.wti
        self.daily_vol = 0.02
        self.lag_days = rng.randint(3, 7)
        self.supply_beta = 0.005       # daily drift per unit z-score of lagged supply-on-water (weak, as intended)
        self.reversion = 0.015         # pull back toward the opening level so long runs stay in a plausible band
        self.laden_history: list[float] = []
        self.last_close: dict[str, float] = self._levels(self.wti, self.spread)
        self.day_open: dict[str, float] = dict(self.last_close)
        self.day_high: dict[str, float] = dict(self.last_close)
        self.day_low: dict[str, float] = dict(self.last_close)

    @staticmethod
    def _levels(wti: float, spread: float) -> dict[str, float]:
        brent = wti + spread
        # Real-world proxy levels (Donald, 2026-12-28): USO ~ 1.1 x WTI (post-2020 reverse split), BNO ~ 0.42 x Brent.
        return {"CL=F": wti, "BZ=F": brent, "USO": wti * USO_PER_WTI, "BNO": brent * BNO_PER_BRENT}

    def supply_zscore(self) -> float:
        """z-score of lagged laden tonnage vs the trailing 30-day window (0 while history is short)."""
        idx = len(self.laden_history) - 1 - self.lag_days
        if idx < 5:
            return 0.0
        window = self.laden_history[max(0, idx - 30): idx + 1]
        mean = sum(window) / len(window)
        var = sum((x - mean) ** 2 for x in window) / max(1, len(window) - 1)
        sd = math.sqrt(var) or 1.0
        return (self.laden_history[idx] - mean) / sd

    def daily_bar(self, day: datetime, laden_tonnes: float) -> list[PricePoint]:
        """Advance one simulated day and return OHLC bars for every symbol, stamped at the END of ``day``.

        ``day`` names the trading day (any instant in it, normally 00:00 UTC); the bars carry
        ``end_of_day(day)`` = 23:59:59 UTC (Donald's finding 4a), the same label the ``db.py`` migration gives
        bars stored before this change, so a day's close is visible under the clock cap only once the day is over.
        """
        stamp = end_of_day(day)
        self.laden_history.append(laden_tonnes)
        z = max(-2.5, min(2.5, self.supply_zscore()))
        drift = -self.supply_beta * z + self.reversion * math.log(self.anchor / self.wti)
        r = drift + self.rng.gauss(0.0, self.daily_vol)
        self.spread = min(5.0, max(3.0, self.spread + self.rng.gauss(0.0, 0.12)))
        self.wti = max(15.0, self.wti * math.exp(r))
        closes = self._levels(self.wti, self.spread)
        bars: list[PricePoint] = []
        for sym, close in closes.items():
            o = self.day_open.get(sym, close)
            hi = max(self.day_high.get(sym, close), close, o) * (1 + abs(self.rng.gauss(0, 0.003)))
            lo = min(self.day_low.get(sym, close), close, o) * (1 - abs(self.rng.gauss(0, 0.003)))
            vol = {"CL=F": 250_000, "BZ=F": 180_000, "USO": 4_000_000, "BNO": 600_000}[sym] * self.rng.uniform(0.6, 1.4)
            bars.append(PricePoint(symbol=sym, ts=stamp, open=round(o, 2), high=round(hi, 2), low=round(lo, 2),
                                   close=round(close, 2), volume=round(vol), source=PRICE_SOURCE_DAILY))
        self.last_close = closes
        self.day_open = dict(closes)
        self.day_high = dict(closes)
        self.day_low = dict(closes)
        return bars

    def tick(self, ts: datetime, sim_dt_seconds: float) -> list[PricePoint]:
        """Intraday tick: diffuse every symbol by a fraction of the daily vol scaled by elapsed sim time."""
        frac = max(sim_dt_seconds, 1.0) / 86400.0
        shock = self.rng.gauss(0.0, self.daily_vol * math.sqrt(frac))
        self.wti = max(15.0, self.wti * math.exp(shock))
        levels = self._levels(self.wti, self.spread)
        out: list[PricePoint] = []
        for sym, px in levels.items():
            px = px * (1 + self.rng.gauss(0, 0.0004))
            self.last_close[sym] = px
            self.day_high[sym] = max(self.day_high.get(sym, px), px)
            self.day_low[sym] = min(self.day_low.get(sym, px), px)
            out.append(PricePoint(symbol=sym, ts=ts, open=round(px, 2), high=round(px, 2), low=round(px, 2),
                                  close=round(px, 2), volume=None, source=PRICE_SOURCE_TICK))
        return out


# --------------------------------------------------------------------------------------
# The connector
# --------------------------------------------------------------------------------------


@dataclass
class _RegionAcc:
    """Accumulator for one :class:`RegionStats` row built from the simulator's true state."""

    vessels: int = 0
    laden_vessels: int = 0
    laden_tonnes: float = 0.0
    laden_bbl: float = 0.0
    floating_bbl: float = 0.0
    loadings_bbl: float = 0.0
    discharges_bbl: float = 0.0
    speed_sum: float = 0.0
    speed_n: int = 0

    def to_stats(self, region: str, ts: datetime) -> RegionStats:
        return RegionStats(region=region, ts=ts, vessels=self.vessels, laden_vessels=self.laden_vessels,
                           laden_tonnes=round(self.laden_tonnes, 1), laden_bbl=round(self.laden_bbl, 1),
                           floating_storage_bbl=round(self.floating_bbl, 1),
                           loadings_bbl_per_day=round(self.loadings_bbl, 1),
                           discharges_bbl_per_day=round(self.discharges_bbl, 1),
                           avg_laden_speed_kn=round(self.speed_sum / self.speed_n, 2) if self.speed_n else None)


class SimulatorConnector(Connector):
    """Synthetic world: tankers, aircraft and prices, fully offline and deterministic per seed.

    Constructor arguments override ``connectors.simulator.*`` from config (used by tests).
    Class-level readers: :attr:`fleet` (list of :class:`SimShip`), :attr:`ships_by_mmsi`,
    :attr:`aircraft_fleet`, :attr:`ports`, :attr:`prices`, :attr:`sim_time`.
    """

    name = "simulator"
    kind = "sim"
    requires_key = False
    key_names: tuple[str, ...] = ()
    monthly_cost_usd = 0.0

    TICK_REAL_SECONDS = 1.0
    AIRCRAFT_REAL_SECONDS = 5.0
    PRICE_REAL_SECONDS = 10.0
    #: Also emit a price tick whenever this much *simulated* time has passed (R5: a price older than 30 simulated
    #: minutes blocks every trade, so at x60 the old 10-real-second cadence = 10 simulated hours left the bot stale).
    PRICE_SIM_SECONDS = 15 * 60.0
    BACKFILL_DAYS = 60
    BACKFILL_STEP_HOURS = 6
    STORAGE_PLAYER_SHARE = 0.15   # ships that *may* do floating storage (~4 % of fleet sits in storage at any time)
    STORAGE_INITIAL_SHARE = 0.04  # ships sitting in floating storage at t0

    def __init__(self, fleet_size: int | None = None, aircraft: int | None = None,
                 speed_factor: float | None = None, seed: int | None = None) -> None:
        super().__init__()
        cfg = settings.get("connectors.simulator", {}) or {}
        self.fleet_size = int(fleet_size if fleet_size is not None else cfg.get("fleet_size", 420))
        self.aircraft_n = int(aircraft if aircraft is not None else cfg.get("aircraft", 300))
        self.speed_factor = float(speed_factor if speed_factor is not None else cfg.get("speed_factor", 60.0))
        self.seed = int(seed if seed is not None else cfg.get("seed", 7))
        #: True for a throw-away instance (research scenario builder): write to its own database but publish
        #: nothing on the process-wide bus, or the live bot marks its positions at made-up history prices.
        self.quiet = False
        self.rng = random.Random(self.seed)
        self.sim_time: datetime = utcnow()
        self.ports: list[Port] = list(PORTS)
        self.export_ports = [p for p in PORTS if p.role in ("export", "both")]
        self.import_ports = [p for p in PORTS if p.role in ("import", "both")]
        self.storage_spots = list(STORAGE_SPOTS)
        self.fleet: list[SimShip] = []
        self.ships_by_mmsi: dict[int, SimShip] = {}
        self.aircraft_fleet: list[SimAircraft] = []
        self.prices = PriceModel(random.Random(self.seed * 7919 + 1))
        #: finished daily bars stored but not yet published (their 23:59:59 stamp is still ahead of the clock)
        self._unpublished_daily: list[PricePoint] = []
        self._air_rng = random.Random(self.seed * 104729 + 2)
        self._db: Database | None = None
        self.backfilled = False
        self.laden_tonnes_history: list[tuple[datetime, float]] = []
        #: False while something else (the replay driver) owns the process clock: the loop then neither
        #: advances the world nor touches ``models.set_clock_offset`` until :meth:`reclaim_clock`.
        self.owns_clock: bool = True
        self._build_fleet()
        self._build_aircraft()

    # ------------------------------------------------------------------ speed / pause / clock ownership
    MAX_SPEED_FACTOR = 600.0

    def set_speed(self, factor: float) -> float:
        """Set the speed (simulated minutes per real second), clamped to ``0..600``; ``0`` pauses the world
        (the clock freezes at :attr:`sim_time`). Applies to the running loop at once. Returns the value set."""
        try:
            f = float(factor)
        except (TypeError, ValueError):
            f = self.speed_factor
        if f != f:  # NaN
            f = self.speed_factor
        self.speed_factor = min(self.MAX_SPEED_FACTOR, max(0.0, f))
        return self.speed_factor

    @property
    def paused(self) -> bool:
        return self.speed_factor <= 0.0

    def pause(self) -> float:
        """Freeze the simulated world (speed 0); remembers the speed for :meth:`resume`."""
        if self.speed_factor > 0:
            self._resume_speed = self.speed_factor
        self.speed_factor = 0.0
        return self.speed_factor

    def resume(self, factor: float | None = None) -> float:
        """Continue at ``factor`` (default: the speed before :meth:`pause`, else the configured one)."""
        if factor is None:
            factor = getattr(self, "_resume_speed", None) or float(
                (settings.get("connectors.simulator", {}) or {}).get("speed_factor", 60.0))
        return self.set_speed(factor)

    def release_clock(self) -> None:
        """Hand the process clock to another driver (replay): the loop stops moving and stops re-asserting
        the offset. The world is also paused so no row is written while the clock is not ours."""
        if self.owns_clock:
            self.pause()
        self.owns_clock = False

    def reclaim_clock(self, resume: bool = True) -> None:
        """Take the process clock back: offset returns to ``sim_time - realnow()``; optionally resume moving."""
        self.owns_clock = True
        if self._task is not None and not self._task.done():
            set_clock_offset(self.sim_time - realnow())
        if resume:
            self.resume()

    def clock_state(self) -> dict[str, Any]:
        """``{factor, paused, sim_time, vessels, owns_clock}`` for ``/api/sim/status``."""
        return {"factor": self.speed_factor, "paused": self.paused, "sim_time": self.sim_time.isoformat(),
                "vessels": len(self.fleet), "owns_clock": self.owns_clock,
                "running": bool(self._task is not None and not self._task.done())}

    # ------------------------------------------------------------------ fleet generation
    def _class_counts(self) -> dict[VesselClass, int]:
        """Largest-remainder allocation of ``fleet_size`` across classes (exact for 100-ship multiples)."""
        raw = {c: self.fleet_size * t["share"] for c, t in SIM_CLASS_TABLE.items()}
        counts = {c: int(math.floor(v)) for c, v in raw.items()}
        rem = self.fleet_size - sum(counts.values())
        for c, _ in sorted(raw.items(), key=lambda kv: kv[1] - math.floor(kv[1]), reverse=True)[:rem]:
            counts[c] += 1
        return counts

    def _build_fleet(self) -> None:
        rng = self.rng
        names = [f"{a} {b}" for a in NAME_PREFIXES for b in NAME_SUFFIXES]
        rng.shuffle(names)
        used_mmsi: set[int] = set()
        used_imo: set[int] = set()
        classes: list[VesselClass] = []
        for c, n in self._class_counts().items():
            classes.extend([c] * n)
        rng.shuffle(classes)
        for i, vclass in enumerate(classes):
            tbl = SIM_CLASS_TABLE[vclass]
            mid, flag = rng.choice(MID_FLAGS)
            while True:
                mmsi = mid * 1_000_000 + rng.randint(0, 999_999)
                if mmsi not in used_mmsi:
                    used_mmsi.add(mmsi)
                    break
            while True:
                six = rng.randint(900_000, 999_999)
                imo = six * 10 + imo_check_digit(six)
                if imo not in used_imo:
                    used_imo.add(imo)
                    break
            jitter = rng.uniform(0.96, 1.04)
            length = round(tbl["length_m"] * jitter, 1)
            beam = round(tbl["beam_m"] * rng.uniform(0.97, 1.03), 1)
            design_draught = round(tbl["design_draught_m"] * rng.uniform(0.96, 1.04), 1)
            dwt = round(tbl["dwt_t"] * jitter * rng.uniform(0.95, 1.05), -2)
            name = names[i % len(names)] if i < len(names) else f"{names[i % len(names)]} {i // len(names) + 1}"
            static = VesselStatic(mmsi=mmsi, imo=imo, name=name, ship_type=rng.choice([80, 80, 80, 81, 82, 89]),
                                  length_m=length, beam_m=beam, design_draught_m=design_draught, dwt_t=dwt,
                                  vessel_class=vclass, flag=flag, updated_at=self.sim_time)
            mode_roll = rng.random()
            report_mode = "never" if mode_roll < 0.05 else "late" if mode_roll < 0.20 else "prompt"
            ballast_ratio = rng.uniform(0.40, 0.48)
            ship = SimShip(static=static, vclass=vclass, design_draught=design_draught, dwt=dwt, lat=0.0, lon=0.0,
                           state=VoyageState.BALLAST_TRANSIT, speed_laden=rng.uniform(11.0, 13.0),
                           speed_ballast=rng.uniform(12.5, 14.5), laden_ratio=rng.uniform(0.90, 0.98),
                           ballast_ratio=ballast_ratio, true_draught=ballast_ratio * design_draught,
                           reported_draught=ballast_ratio * design_draught, report_mode=report_mode,
                           report_lag_h=rng.uniform(6, 48) if report_mode == "late" else 0.0,
                           weather=rng.uniform(0.94, 1.04), is_storage_player=rng.random() < self.STORAGE_PLAYER_SHARE)
            self.fleet.append(ship)
            self.ships_by_mmsi[mmsi] = ship
        self._place_initial_states()

    def _place_initial_states(self) -> None:
        """Scatter the fleet across voyage states so the world looks mature at t0."""
        rng = self.rng
        n_storage = max(0, round(self.fleet_size * self.STORAGE_INITIAL_SHARE))
        players = [s for s in self.fleet if s.is_storage_player]
        storage_now = set(id(s) for s in players[:n_storage])
        for ship in self.fleet:
            if id(ship) in storage_now:
                self._begin_floating_storage(ship, spot=rng.choice(self.storage_spots), initial=True)
                continue
            roll = rng.random()
            if roll < 0.06:
                port = self._choose_export_port(ship)
                self._begin_port_stay(ship, port, VoyageState.LOADING, progress=rng.random())
            elif roll < 0.46:
                self._begin_voyage(ship, laden=True, progress=rng.random())
            elif roll < 0.52:
                port = self._choose_import_port(ship, rng.choice(self.export_ports))
                ship.true_draught = ship.laden_ratio * ship.design_draught
                self._begin_port_stay(ship, port, VoyageState.DISCHARGING, progress=rng.random())
            elif roll < 0.92:
                self._begin_voyage(ship, laden=False, progress=rng.random())
            else:
                laden = rng.random() < 0.5
                port = self._choose_import_port(ship, rng.choice(self.export_ports)) if laden else self._choose_export_port(ship)
                ship.true_draught = (ship.laden_ratio if laden else ship.ballast_ratio) * ship.design_draught
                self._begin_anchor_wait(ship, port, VoyageState.DISCHARGING if laden else VoyageState.LOADING)
            ship.reported_draught = ship.true_draught if ship.report_mode != "never" else round(
                ship.design_draught * rng.choice([ship.ballast_ratio, ship.laden_ratio]), 1)
            ship.pending_draught = None
            ship.transitions = [(self.sim_time, ship.state)]

    def _build_aircraft(self) -> None:
        rng = self._air_rng
        used: set[str] = set()
        for _ in range(self.aircraft_n):
            while True:
                icao = f"{rng.randint(0x0A0000, 0xC0FFFF):06x}"
                if icao not in used:
                    used.add(icao)
                    break
            origin, dest = rng.sample(AIRPORTS, 2)
            ac = SimAircraft(icao24=icao, callsign=f"{rng.choice(AIRLINE_CODES)}{rng.randint(10, 9999)}", origin=origin,
                             dest=dest, lat=origin[1], lon=origin[2], alt_m=rng.uniform(9000, 12000),
                             speed_ms=rng.uniform(220, 260))
            total = haversine_nm(origin[1], origin[2], dest[1], dest[2])
            brg = bearing_deg(origin[1], origin[2], dest[1], dest[2])
            ac.lat, ac.lon = destination_point(origin[1], origin[2], brg, total * rng.random())
            ac.heading = bearing_deg(ac.lat, ac.lon, dest[1], dest[2])
            self.aircraft_fleet.append(ac)

    # ------------------------------------------------------------------ voyage planning
    def _blocked_for(self, ship: SimShip, laden: bool) -> frozenset[str]:
        blocked: set[str] = set()
        if ship.vclass in NO_PANAMA_CLASSES:
            blocked |= PANAMA_NODES
        if laden and ship.vclass == VesselClass.VLCC:
            blocked |= SUEZ_NODES
        return frozenset(blocked)

    def _choose_export_port(self, ship: SimShip, near: Optional[Port] = None) -> Port:
        """Pick a loading port; smaller tankers favour shorter hauls from where they are."""
        cands = [p for p in self.export_ports if p is not ship.dest_port]
        if ship.vclass in (VesselClass.VLCC, VesselClass.SUEZMAX):
            weights = [3.0 if p.region in ("Persian Gulf", "West Africa", "US Gulf") else 1.0 for p in cands]
        else:
            ref = near or ship.dest_port
            weights = []
            for p in cands:
                d = haversine_nm(ref.lat, ref.lon, p.lat, p.lon) if ref else 3000.0
                weights.append(1.0 / (1.0 + d / 1500.0))
        return self.rng.choices(cands, weights=weights, k=1)[0]

    def _choose_import_port(self, ship: SimShip, origin: Port) -> Port:
        cands = [p for p in self.import_ports if p is not origin]
        weights = []
        for p in cands:
            d = haversine_nm(origin.lat, origin.lon, p.lat, p.lon)
            if ship.vclass in (VesselClass.VLCC, VesselClass.SUEZMAX):
                w = 3.0 if p.region in ("China", "India", "Korea", "Japan", "Singapore") else 1.0
            else:
                w = 1.0 / (1.0 + d / 2500.0)
            weights.append(w)
        return self.rng.choices(cands, weights=weights, k=1)[0]

    def _set_route(self, ship: SimShip, origin: Port, dest: Port, laden: bool) -> None:
        ship.route = SEA_GRAPH.route(origin, dest, self._blocked_for(ship, laden))
        ship.origin_port = origin
        ship.dest_port = dest
        self._update_destination(ship, announce=True)

    def _update_destination(self, ship: SimShip, announce: bool = False) -> None:
        """Refresh destination/ETA on the static record.

        A new destination (or ``announce``) emits a static message; a plain ETA refresh is kept
        in memory and rides along with the next static message, like a real AIS type-5 update.
        """
        dest = ship.dest_port
        if dest is None:
            return
        remaining = route_length_nm((ship.lat, ship.lon), ship.route)
        speed = ship.speed_laden if ship.state == VoyageState.LADEN_TRANSIT else ship.speed_ballast
        eta = self.sim_time + timedelta(hours=remaining / max(speed, 1.0))
        new_dest = dest.name.upper()
        new_eta = eta.strftime("%Y-%m-%d %H:%M")
        changed = ship.static.destination != new_dest
        if changed or ship.static.eta != new_eta:
            ship.static = ship.static.model_copy(update={"destination": new_dest, "eta": new_eta, "updated_at": self.sim_time})
        if changed or announce:
            ship.static_dirty = True

    def _transition(self, ship: SimShip, state: VoyageState) -> None:
        ship.state = state
        ship.transitions.append((self.sim_time, state))
        if len(ship.transitions) > 64:
            del ship.transitions[:-64]

    def _begin_voyage(self, ship: SimShip, laden: bool, progress: float = 0.0, origin: Optional[Port] = None) -> None:
        """Start a transit.  ``progress`` > 0 teleports the ship part-way along the route (initial placement)."""
        rng = self.rng
        if laden:
            origin = origin or ship.dest_port or rng.choice(self.export_ports)
            dest = self._choose_import_port(ship, origin)
            ship.laden_ratio = rng.uniform(0.90, 0.98)
            ship.true_draught = ship.laden_ratio * ship.design_draught
            self._transition(ship, VoyageState.LADEN_TRANSIT)
        else:
            origin = origin or ship.dest_port or rng.choice(self.import_ports)
            dest = self._choose_export_port(ship, near=origin)
            ship.ballast_ratio = rng.uniform(0.40, 0.48)
            ship.true_draught = ship.ballast_ratio * ship.design_draught
            self._transition(ship, VoyageState.BALLAST_TRANSIT)
        ship.lat, ship.lon = origin.lat, origin.lon
        ship.nav_status = NAV_UNDERWAY
        ship.sog = ship.speed_laden if laden else ship.speed_ballast
        self._set_route(ship, origin, dest, laden)
        if progress > 0:
            total = route_length_nm((ship.lat, ship.lon), ship.route)
            self._move_along_route(ship, total * progress)
            self._update_destination(ship)
        if ship.route:
            ship.cog = ship.heading = bearing_deg(ship.lat, ship.lon, *ship.route[0])

    def _begin_port_stay(self, ship: SimShip, port: Port, state: VoyageState, progress: float = 0.0) -> None:
        rng = self.rng
        hours = rng.uniform(24, 36) if state == VoyageState.LOADING else rng.uniform(24, 48)
        ship.hours_total = hours
        ship.hours_left = hours * (1.0 - progress)
        ship.lat = port.lat + rng.uniform(-0.01, 0.01)
        ship.lon = port.lon + rng.uniform(-0.01, 0.01)
        ship.sog = 0.0
        ship.nav_status = NAV_MOORED
        ship.dest_port = port
        ship.route = []
        if state == VoyageState.LOADING:
            ship.ballast_ratio = rng.uniform(0.40, 0.48) if progress == 0 else ship.ballast_ratio
            ship.laden_ratio = rng.uniform(0.90, 0.98)
        self._transition(ship, state)
        self._update_port_draught(ship)
        if ship.static.destination != port.name.upper():
            ship.static = ship.static.model_copy(update={"destination": port.name.upper(), "eta": self.sim_time.strftime("%Y-%m-%d %H:%M"),
                                                         "updated_at": self.sim_time})
            ship.static_dirty = True

    def _begin_anchor_wait(self, ship: SimShip, port: Port, after: VoyageState) -> None:
        rng = self.rng
        ship.hours_total = ship.hours_left = rng.uniform(6, 48)
        ship.after_wait = after
        ship.dest_port = port
        ship.route = []
        brg, dist = rng.uniform(0, 360), rng.uniform(3, 9)
        ship.lat, ship.lon = destination_point(port.lat, port.lon, brg, dist)
        ship.sog = 0.0
        ship.nav_status = NAV_ANCHORED
        self._transition(ship, VoyageState.ANCHORED_WAITING)

    def _begin_floating_storage(self, ship: SimShip, spot: Port, initial: bool = False) -> None:
        rng = self.rng
        days = rng.uniform(7, 40)
        ship.hours_total = days * 24
        ship.hours_left = ship.hours_total * (rng.random() if initial else 1.0)
        if initial:  # placed here at t0: give it a cargo; otherwise it arrives with the cargo it loaded
            ship.laden_ratio = rng.uniform(0.90, 0.98)
            ship.true_draught = ship.laden_ratio * ship.design_draught
            ship.reported_draught = ship.true_draught
        ship.dest_port = spot
        ship.route = []
        ship.lat, ship.lon = destination_point(spot.lat, spot.lon, rng.uniform(0, 360), rng.uniform(1, 12))
        ship.sog = rng.uniform(0.1, 0.9)
        ship.nav_status = NAV_ANCHORED
        self._transition(ship, VoyageState.FLOATING_STORAGE)
        if ship.static.destination != spot.name.upper():
            ship.static = ship.static.model_copy(update={"destination": spot.name.upper(), "eta": None, "updated_at": self.sim_time})
            ship.static_dirty = True

    # ------------------------------------------------------------------ draught reporting
    def _schedule_draught_report(self, ship: SimShip) -> None:
        """AIS draught is typed in by the crew: most update on departure, 15 % 6-48 h late, 5 % never."""
        if ship.report_mode == "never":
            return
        if ship.report_mode == "late":
            ship.pending_draught = (self.sim_time + timedelta(hours=ship.report_lag_h * self.rng.uniform(0.7, 1.3)), ship.true_draught)
        else:
            ship.pending_draught = (self.sim_time + timedelta(minutes=self.rng.uniform(5, 90)), ship.true_draught)

    def _apply_pending_draught(self, ship: SimShip) -> None:
        if ship.pending_draught and self.sim_time >= ship.pending_draught[0]:
            ship.reported_draught = round(ship.pending_draught[1], 1)
            ship.pending_draught = None
            ship.static = ship.static.model_copy(update={"updated_at": self.sim_time})
            ship.static_dirty = True

    def _update_port_draught(self, ship: SimShip) -> None:
        """Interpolate the true draught while loading (rising) or discharging (falling)."""
        frac = 1.0 - max(0.0, ship.hours_left) / max(ship.hours_total, 1e-6)
        lo, hi = ship.ballast_ratio * ship.design_draught, ship.laden_ratio * ship.design_draught
        if ship.state == VoyageState.LOADING:
            ship.true_draught = lo + (hi - lo) * frac
        elif ship.state == VoyageState.DISCHARGING:
            ship.true_draught = hi - (hi - lo) * frac

    # ------------------------------------------------------------------ kinematics
    def _move_along_route(self, ship: SimShip, dist_nm: float) -> None:
        """Advance ``dist_nm`` along the remaining waypoint chain, popping reached waypoints."""
        while dist_nm > 1e-6 and ship.route:
            tlat, tlon = ship.route[0]
            d = haversine_nm(ship.lat, ship.lon, tlat, tlon)
            brg = bearing_deg(ship.lat, ship.lon, tlat, tlon) if d > 1e-6 else ship.cog
            if dist_nm >= d:
                ship.lat, ship.lon = tlat, tlon
                ship.route.pop(0)
                dist_nm -= d
            else:
                ship.lat, ship.lon = destination_point(ship.lat, ship.lon, brg, dist_nm)
                dist_nm = 0.0
            ship.cog = brg
        if ship.route:
            ship.cog = bearing_deg(ship.lat, ship.lon, *ship.route[0])
        ship.heading = (ship.cog + self.rng.gauss(0, 1.5)) % 360

    def _advance_ship(self, ship: SimShip, dt_h: float) -> None:
        rng = self.rng
        # slowly varying weather factor (Ornstein-Uhlenbeck toward 1.0)
        ship.weather += 0.08 * (1.0 - ship.weather) * dt_h / 24 + rng.gauss(0, 0.012) * math.sqrt(dt_h / 24)
        ship.weather = min(1.08, max(0.85, ship.weather))
        self._apply_pending_draught(ship)
        st = ship.state
        if st in (VoyageState.LADEN_TRANSIT, VoyageState.BALLAST_TRANSIT):
            base = ship.speed_laden if st == VoyageState.LADEN_TRANSIT else ship.speed_ballast
            ship.sog = max(4.0, base * ship.weather * (1 + rng.gauss(0, 0.03)))
            ship.nav_status = NAV_UNDERWAY
            self._move_along_route(ship, ship.sog * dt_h)
            if not ship.route:
                self._arrive(ship)
            elif rng.random() < dt_h / (24 * 2.5):  # refresh ETA about every 2-3 days
                self._update_destination(ship)
        elif st in (VoyageState.LOADING, VoyageState.DISCHARGING):
            ship.hours_left -= dt_h
            ship.sog = 0.0
            ship.nav_status = NAV_MOORED
            ship.heading = (ship.heading + rng.gauss(0, 0.5)) % 360
            self._update_port_draught(ship)
            if ship.hours_left <= 0:
                self._finish_port_stay(ship)
        elif st == VoyageState.ANCHORED_WAITING:
            ship.hours_left -= dt_h
            ship.sog = abs(rng.gauss(0.0, 0.15))
            ship.nav_status = NAV_ANCHORED
            ship.heading = (ship.heading + rng.gauss(0, 8)) % 360
            if ship.hours_left <= 0 and ship.after_wait and ship.dest_port:
                nxt, port = ship.after_wait, ship.dest_port
                ship.after_wait = None
                self._begin_port_stay(ship, port, nxt)
        elif st == VoyageState.FLOATING_STORAGE:
            ship.hours_left -= dt_h
            ship.sog = min(0.95, abs(rng.gauss(0.3, 0.25)))
            ship.nav_status = NAV_ANCHORED
            ship.cog = ship.heading = (ship.heading + rng.gauss(0, 25)) % 360
            # drift, but stay within ~15 nm of the anchorage
            spot = ship.dest_port
            nlat, nlon = destination_point(ship.lat, ship.lon, ship.cog, ship.sog * dt_h)
            if spot is None or haversine_nm(nlat, nlon, spot.lat, spot.lon) < 15:
                ship.lat, ship.lon = nlat, nlon
            if ship.hours_left <= 0:
                self._depart_storage(ship)

    def _arrive(self, ship: SimShip) -> None:
        rng = self.rng
        port = ship.dest_port
        assert port is not None
        if port.role == "storage":
            self._begin_floating_storage(ship, port)
            return
        laden = ship.state == VoyageState.LADEN_TRANSIT
        nxt = VoyageState.DISCHARGING if laden else VoyageState.LOADING
        if rng.random() < (0.35 if laden else 0.30):
            self._begin_anchor_wait(ship, port, nxt)
        else:
            self._begin_port_stay(ship, port, nxt)

    def _finish_port_stay(self, ship: SimShip) -> None:
        rng = self.rng
        port = ship.dest_port
        assert port is not None
        if ship.state == VoyageState.LOADING:
            ship.true_draught = ship.laden_ratio * ship.design_draught
            ship.voyages += 1
            self._schedule_draught_report(ship)
            if ship.is_storage_player and rng.random() < 0.6:
                spot = min(self.storage_spots, key=lambda s: haversine_nm(port.lat, port.lon, s.lat, s.lon) * rng.uniform(0.6, 1.4))
                self._transition(ship, VoyageState.LADEN_TRANSIT)
                ship.nav_status = NAV_UNDERWAY
                ship.sog = ship.speed_laden
                self._set_route(ship, port, spot, laden=True)
            else:
                self._transition(ship, VoyageState.LADEN_TRANSIT)
                ship.nav_status = NAV_UNDERWAY
                ship.sog = ship.speed_laden
                self._set_route(ship, port, self._choose_import_port(ship, port), laden=True)
        else:  # DISCHARGING
            ship.ballast_ratio = rng.uniform(0.40, 0.48)
            ship.true_draught = ship.ballast_ratio * ship.design_draught
            self._schedule_draught_report(ship)
            self._transition(ship, VoyageState.BALLAST_TRANSIT)
            ship.nav_status = NAV_UNDERWAY
            ship.sog = ship.speed_ballast
            self._set_route(ship, port, self._choose_export_port(ship, near=port), laden=False)
        if ship.route:
            ship.cog = ship.heading = bearing_deg(ship.lat, ship.lon, *ship.route[0])

    def _depart_storage(self, ship: SimShip) -> None:
        spot = ship.dest_port
        assert spot is not None
        self._transition(ship, VoyageState.LADEN_TRANSIT)
        ship.nav_status = NAV_UNDERWAY
        ship.sog = ship.speed_laden
        self._set_route(ship, spot, self._choose_import_port(ship, spot), laden=True)
        if ship.route:
            ship.cog = ship.heading = bearing_deg(ship.lat, ship.lon, *ship.route[0])

    def _advance_aircraft(self, dt_s: float) -> None:
        rng = self._air_rng
        for ac in self.aircraft_fleet:
            if ac.on_ground:
                ac.ground_hours_left -= dt_s / 3600
                if ac.ground_hours_left <= 0:
                    ac.on_ground = False
                    ac.origin = ac.dest
                    ac.dest = rng.choice([a for a in AIRPORTS if a[0] != ac.origin[0]])
                    ac.alt_m = rng.uniform(9000, 12000)
                    ac.speed_ms = rng.uniform(220, 260)
                    ac.callsign = f"{ac.callsign[:3]}{rng.randint(10, 9999)}"
                continue
            remaining = haversine_nm(ac.lat, ac.lon, ac.dest[1], ac.dest[2])
            step = ac.speed_ms * dt_s / 1852.0
            if step >= remaining:
                ac.lat, ac.lon = ac.dest[1], ac.dest[2]
                ac.on_ground = True
                ac.ground_hours_left = rng.uniform(1.0, 3.0)
            else:
                ac.heading = bearing_deg(ac.lat, ac.lon, ac.dest[1], ac.dest[2])
                ac.lat, ac.lon = destination_point(ac.lat, ac.lon, ac.heading, step)
                ac.alt_m = min(12500, max(8500, ac.alt_m + rng.gauss(0, 60)))

    # ------------------------------------------------------------------ aggregate readers
    def laden_tonnes_at_sea(self) -> float:
        """Total true cargo tonnes aboard ships that are not alongside a berth."""
        return sum(s.cargo_tonnes for s in self.fleet if s.state not in (VoyageState.LOADING, VoyageState.DISCHARGING))

    def state_counts(self) -> dict[str, int]:
        out: dict[str, int] = {s.value: 0 for s in VoyageState}
        for s in self.fleet:
            out[s.state.value] += 1
        return out

    def snapshot(self, ts: Optional[datetime] = None) -> list[Position]:
        """Current :class:`Position` for every ship (what a full AIS sweep would see)."""
        ts = ts or self.sim_time
        return [s.position(ts) for s in self.fleet]

    def aircraft_snapshot(self, ts: Optional[datetime] = None) -> list[Aircraft]:
        ts = ts or self.sim_time
        return [a.model(ts) for a in self.aircraft_fleet]

    def airborne_count(self) -> int:
        return sum(1 for a in self.aircraft_fleet if not a.on_ground)

    def _daily_aircraft_count(self, day: date) -> int:
        """Plausible daily flight count: weekday pattern, mild noise, scaled to the configured aircraft number."""
        weekday = day.weekday()
        pattern = {0: 1.0, 1: 0.98, 2: 0.99, 3: 1.02, 4: 1.06, 5: 0.88, 6: 0.93}[weekday]
        return max(1, round(self.aircraft_n * pattern * self._air_rng.uniform(0.95, 1.05)))

    # ------------------------------------------------------------------ core step
    def advance(self, sim_dt_seconds: float) -> list[SimShip]:
        """Pure simulation step (no I/O): move the world ``sim_dt_seconds`` forward.

        Returns the ships whose static data (destination / ETA / reported draught) changed.
        """
        dt_h = sim_dt_seconds / 3600.0
        self.sim_time = self.sim_time + timedelta(seconds=sim_dt_seconds)
        for ship in self.fleet:
            self._advance_ship(ship, dt_h)
        self._advance_aircraft(sim_dt_seconds)
        return [s for s in self.fleet if s.static_dirty]

    def _emit_count(self, real_seconds: float) -> int:
        """~fleet/6 position reports per real second at speed_factor 60, scaled with the factor."""
        frac = (self.speed_factor / 60.0) / 6.0 * real_seconds
        return max(1, min(len(self.fleet), int(round(len(self.fleet) * frac))))

    async def step(self, sim_dt_seconds: float, emit_fraction: float | None = None, persist: bool = True) -> dict[str, Any]:
        """Advance the world and emit a batch of AIS messages.

        * ``emit_fraction``: share of the fleet that reports this tick (default: see :meth:`_emit_count`).
        * ``persist``: write to the connected DB (if any) and publish on the bus.

        Returns ``{"positions": [...], "statics": [...], "sim_time": datetime}``.
        """
        dirty = self.advance(sim_dt_seconds)
        if emit_fraction is None:
            k = self._emit_count(self.TICK_REAL_SECONDS)
        else:
            k = max(0, min(len(self.fleet), int(round(len(self.fleet) * emit_fraction))))
        reporters = self.rng.sample(self.fleet, k) if k else []
        positions = [s.position(self.sim_time) for s in reporters]
        statics = [s.static for s in dirty]
        for s in dirty:
            s.static_dirty = False
        if persist:
            await self._persist_and_publish(positions, statics)
        return {"positions": positions, "statics": statics, "sim_time": self.sim_time}

    async def _persist_and_publish(self, positions: list[Position], statics: list[VesselStatic]) -> None:
        db = self._db
        if db is not None:
            if statics:
                await _upsert_many(db, statics)
            if positions:
                await db.add_positions(positions)
        for st in statics:
            await bus.publish("static", st)
        for p in positions:
            await bus.publish("position", p)
        if positions or statics:
            self.mark_live(len(positions) + len(statics))

    async def emit_all_statics(self) -> None:
        """Publish/persist a VesselStatic for every ship (startup sweep)."""
        statics = []
        for s in self.fleet:
            s.static = s.static.model_copy(update={"updated_at": self.sim_time})
            s.static_dirty = False
            statics.append(s.static)
        await self._persist_and_publish([], statics)

    async def emit_aircraft(self, sim_dt_seconds: float = 0.0) -> list[Aircraft]:
        if sim_dt_seconds:
            self._advance_aircraft(sim_dt_seconds)
        rows = self.aircraft_snapshot()
        if self._db is not None:
            await self._db.upsert_aircraft(rows)
        await bus.publish("aircraft", rows)
        self.mark_live(len(rows))
        return rows

    async def emit_price_tick(self, sim_dt_seconds: float) -> list[PricePoint]:
        ticks = self.prices.tick(self.sim_time, sim_dt_seconds)
        if self._db is not None:
            await self._db.add_prices(ticks)
        for t in ticks:
            if not self.quiet:
                await bus.publish("price", t)
        return ticks

    async def emit_daily(self, day: datetime) -> list[PricePoint]:
        """Daily rollover: OHLC bars, aircraft count and laden-tonnage record for ``day`` (00:00 UTC).

        The price bars are stamped ``end_of_day(day)`` (23:59:59 UTC, finding 4a) and stored at once, but a bar is
        **published on the bus only once the clock has passed its stamp**: in the live loop the rollover into
        ``day`` happens at 00:00, so that day's bar waits in :attr:`_unpublished_daily` and goes out at the next
        rollover (when ``utcnow()`` is past ``day`` 23:59:59), exactly when the clock-capped reads start to show
        it. Backfilled history (stamps in the past) is published immediately, as before.
        """
        laden = self.laden_tonnes_at_sea()
        self.laden_tonnes_history.append((day, laden))
        bars = self.prices.daily_bar(day, laden)
        if self._db is not None:
            await self._db.add_prices(bars)
            await self._db.record_aircraft_count(day, self._daily_aircraft_count(day.date()))
            await self._db.set_kv(f"sim:laden_tonnes:{day.date().isoformat()}", f"{laden:.0f}")
        self._unpublished_daily.extend(bars)
        await self._publish_finished_daily()
        return bars

    async def _publish_finished_daily(self) -> None:
        """Publish the stored daily bars whose day is over (``ts <= utcnow()``); keep the rest for later."""
        now = max(utcnow(), self.sim_time) if self.owns_clock else utcnow()
        due = [b for b in self._unpublished_daily if b.ts <= now]
        if not due:
            return
        self._unpublished_daily = [b for b in self._unpublished_daily if b.ts > now]
        if self.quiet:
            return
        for b in sorted(due, key=lambda b: (b.ts, b.symbol)):
            await bus.publish("price", b)

    # ------------------------------------------------------------------ cargo estimates + region statistics
    def _estimate_fn(self):
        """``analytics.cargo.estimate`` if available (written by another implementer), else None."""
        try:
            from ..analytics.cargo import estimate
            return estimate
        except Exception:  # noqa: BLE001
            return None

    def cargo_snapshot(self, positions: list[Position]) -> list[Any]:
        """Cargo estimates for a full position sweep, using the same physics the live CargoEngine applies."""
        fn = self._estimate_fn()
        if fn is None:
            return []
        out = []
        for ship, pos in zip(self.fleet, positions):
            try:
                out.append(fn(ship.static, pos))
            except Exception:  # noqa: BLE001
                continue
        return out

    def region_stats_snapshot(self, ts: Optional[datetime] = None, estimates: Optional[list[Any]] = None,
                              window_hours: float = 24.0) -> list[RegionStats]:
        """Per-region + ``GLOBAL`` :class:`RegionStats` rows for the fleet at ``ts``.

        The live analytics (``analytics.fleet.compute_region_stats``) only see positions from the moment the
        app starts, so without this the signal would have no supply-on-water / floating-storage / loadings
        history after a fresh install. :meth:`backfill` stores one snapshot per simulated day.

        To keep the backfilled series continuous with the live one, stocks are computed from cargo
        *estimates* (reported AIS draught, same ``analytics.cargo.estimate`` as the live engine) when
        ``estimates`` is given, else from the true draught. Floating storage follows the analytics rule
        (laden, slow, in storage for >= 7 days). Loadings/discharges are the cargo of ships that finished
        LOADING / DISCHARGING within ``window_hours`` (from each ship's transition log, ships that never
        report a draught change excluded, as the live analytics could not see them either).
        """
        ts = ts or self.sim_time
        try:
            from ..analytics.regions import REGIONS, port_of, region_of  # written by another implementer; optional
            names = list(REGIONS.keys())
        except Exception:  # noqa: BLE001
            names = []

            def region_of(lat: float, lon: float) -> Optional[str]:  # type: ignore[misc]
                return None

            def port_of(lat: float, lon: float) -> Optional[str]:  # type: ignore[misc]
                return None
        bbl_per_t = float(settings.get("cargo.bbl_per_tonne", 7.33) or 7.33)
        est_by_mmsi = {getattr(e, "mmsi", None): e for e in (estimates or [])}

        def is_laden_state(st: str) -> bool:
            return st == "laden"

        accs: dict[str, _RegionAcc] = {n: _RegionAcc() for n in names}
        glob = _RegionAcc()
        since = ts - timedelta(hours=window_hours)
        at_berth = (VoyageState.LOADING, VoyageState.DISCHARGING)
        for ship in self.fleet:
            region = region_of(ship.lat, ship.lon)
            targets = [glob] + ([accs[region]] if region in accs else [])
            est = est_by_mmsi.get(ship.mmsi)
            if est is not None:
                state = est.state
                tonnes = est.cargo_tonnes if state in ("laden", "partial") else 0.0
                bbl = est.cargo_bbl if state in ("laden", "partial") else 0.0
            else:
                frac = ship.laden_fraction
                state = "laden" if frac >= 0.6 else "partial" if frac >= 0.25 else "ballast"
                tonnes = ship.cargo_tonnes if state != "ballast" else 0.0
                bbl = tonnes * bbl_per_t
            if ship.state in at_berth:
                tonnes = bbl = 0.0
            is_laden = state == "laden"
            # same rule as analytics.fleet.floating_storage: laden, SOG < 1 kn, >= 7 days still, outside port boxes
            elapsed_h = ship.hours_total - ship.hours_left
            in_storage = (ship.state == VoyageState.FLOATING_STORAGE and elapsed_h >= 7 * 24 and ship.sog < 1.0
                          and port_of(ship.lat, ship.lon) is None)
            storage_bbl = bbl if (in_storage and is_laden_state(state)) else 0.0
            loaded = discharged = 0.0
            if ship.report_mode != "never":
                prev: Optional[VoyageState] = None
                for t, st in ship.transitions:
                    if since < t <= ts:
                        cargo_bbl = ship.dwt * 0.97 * ship.laden_ratio * bbl_per_t
                        if st == VoyageState.LADEN_TRANSIT and prev == VoyageState.LOADING:
                            loaded += cargo_bbl
                        elif st == VoyageState.BALLAST_TRANSIT and prev == VoyageState.DISCHARGING:
                            discharged += cargo_bbl
                    prev = st
            for a in targets:
                a.vessels += 1
                a.laden_tonnes += tonnes
                a.laden_bbl += bbl
                if is_laden:
                    a.laden_vessels += 1
                    if ship.sog >= 3.0:
                        a.speed_sum += ship.sog
                        a.speed_n += 1
                a.floating_bbl += storage_bbl
                a.loadings_bbl += loaded
                a.discharges_bbl += discharged
        rows = [acc.to_stats(name, ts) for name, acc in accs.items()]
        rows.append(glob.to_stats("GLOBAL", ts))
        return rows

    # ------------------------------------------------------------------ history backfill
    async def backfill(self, db: Database, days: int = BACKFILL_DAYS, step_hours: int = BACKFILL_STEP_HOURS,
                       end: Optional[datetime] = None, write: bool = True) -> dict[str, int]:
        """Simulate ``days`` of history ending at ``end`` (default now) and write it with past timestamps.

        One position per ship per ``step_hours`` (inclusive of both ends, so >= days*24/step_hours
        per ship), a VesselStatic sweep at the start and end, daily price bars and daily aircraft
        counts.  With ``write=False`` it only warms the fleet up (used when the DB already holds
        history from an earlier run).  Returns counters.
        """
        end = end or utcnow()
        start = (end - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)
        self.sim_time = start
        for s in self.fleet:
            s.static = s.static.model_copy(update={"updated_at": start})
            s.transitions = [(start, s.state)]
        self._db = db if write else None
        counters = {"positions": 0, "statics": 0, "price_bars": 0, "days": 0, "region_stats": 0, "cargo": 0}
        estimates: list[Any] = []
        if write:
            await db.set_kv(BACKFILL_FLAG_KEY, end.isoformat())      # cleared with the marker at the end
            await _upsert_many(db, [s.static for s in self.fleet])
            for s in self.fleet:
                s.static_dirty = False
            counters["statics"] += len(self.fleet)
            rows = self.snapshot(start)
            await db.add_positions(rows)
            counters["positions"] += len(self.fleet)
            estimates = self.cargo_snapshot(rows)
            if estimates:
                await db.add_cargo(estimates)
                counters["cargo"] += len(estimates)
        steps = int(math.ceil(days * 24 / step_hours))
        last_day = start.date()
        for i in range(1, steps + 1):
            dirty = self.advance(step_hours * 3600)
            new_day = self.sim_time.date() != last_day
            if new_day:
                last_day = self.sim_time.date()
                day_ts = datetime.combine(last_day, datetime.min.time(), tzinfo=timezone.utc)
                bars = await self.emit_daily(day_ts) if write else self.prices.daily_bar(day_ts, self.laden_tonnes_at_sea())
                counters["price_bars"] += len(bars)
                counters["days"] += 1
            if write:
                statics = [s.static for s in dirty]
                await _upsert_many(db, statics)
                counters["statics"] += len(statics)
                rows = self.snapshot(self.sim_time)
                await db.add_positions(rows)
                counters["positions"] += len(rows)
                estimates = self.cargo_snapshot(rows)
                if estimates:
                    await db.add_cargo(estimates)
                    counters["cargo"] += len(estimates)
                if new_day:
                    stats = self.region_stats_snapshot(self.sim_time, estimates)
                    await db.add_region_stats(stats)
                    counters["region_stats"] += len(stats)
            for s in dirty:
                s.static_dirty = False
            if i % 20 == 0:
                await asyncio.sleep(0)  # let the event loop breathe
        # snap to the requested end and settle (fractional remainder is at most one step)
        if self.sim_time < end:
            rem = (end - self.sim_time).total_seconds()
            if rem > 60:
                self.advance(rem)
        self.sim_time = end
        if write:
            # final snapshot stamped at `end` so the live analytics continue a contiguous series
            rows = self.snapshot(end)
            estimates = self.cargo_snapshot(rows)
            stats = self.region_stats_snapshot(end, estimates)
            await db.add_region_stats(stats)
            counters["region_stats"] += len(stats)
            for s in self.fleet:
                s.static = s.static.model_copy(update={"updated_at": end})
                s.static_dirty = False
            await _upsert_many(db, [s.static for s in self.fleet])
            counters["statics"] += len(self.fleet)
            await db.set_kv("sim:backfilled", end.isoformat())
            await db.set_kv("sim:seed", str(self.seed))
            await db.set_kv("sim:fleet_size", str(self.fleet_size))
            await db.conn.execute("DELETE FROM kv WHERE key=?", (BACKFILL_FLAG_KEY,))
            await db.conn.commit()
        self.backfilled = True
        self._db = db
        return counters

    async def discard_partial_backfill(self, db: Database) -> dict[str, int]:
        """Remove the rows an interrupted first-start backfill left behind (no ``sim:backfilled`` marker).

        The backfill commits step by step, so a window closed / Ctrl-C during the ~10 s run leaves tens of
        thousands of orphan positions, cargo rows, price bars and region statistics; a second start would
        then write the whole history again on top of them. Called by :meth:`ensure_backfilled` when the
        in-progress flag is set or simulator-sourced positions exist without the completion marker.
        """
        deleted: dict[str, int] = {}

        async def _del(name: str, sql: str, params: tuple = ()) -> None:
            cur = await db.conn.execute(sql, params)
            deleted[name] = deleted.get(name, 0) + max(cur.rowcount or 0, 0)

        await _del("cargo", "DELETE FROM cargo WHERE mmsi IN (SELECT DISTINCT mmsi FROM positions WHERE source LIKE 'simulator%')")
        await _del("positions", "DELETE FROM positions WHERE source LIKE 'simulator%'")
        await _del("prices", "DELETE FROM prices WHERE source LIKE 'simulator%'")
        if str(settings.data_mode).lower() == "simulation":
            # Pure simulation: every region/aircraft statistic came from the aborted backfill.
            await _del("region_stats", "DELETE FROM region_stats")
            await _del("kv", "DELETE FROM kv WHERE key LIKE 'aircount:%'")
        await _del("kv", "DELETE FROM kv WHERE key=?", (BACKFILL_FLAG_KEY,))
        await db.conn.commit()
        return deleted

    async def ensure_backfilled(self, db: Database) -> bool:
        """Back-fill on first start; otherwise warm the fleet up silently. Returns True if history was written.

        Idempotent: an interrupted earlier backfill is detected (``sim:backfill_in_progress`` flag or
        simulator rows without the ``sim:backfilled`` marker) and discarded before history is rewritten.
        """
        marker = await db.get_kv("sim:backfilled")
        if marker:
            log.info("simulator: history already present (backfilled %s); warming up fleet", marker)
            await self.backfill(db, days=self.BACKFILL_DAYS, write=False)
            return False
        in_progress = await db.get_kv(BACKFILL_FLAG_KEY)
        cur = await db.conn.execute("SELECT 1 FROM positions WHERE source LIKE 'simulator%' LIMIT 1")
        orphans = (await cur.fetchone()) is not None
        if in_progress or orphans:
            deleted = await self.discard_partial_backfill(db)
            log.warning("simulator: discarded an interrupted backfill before starting over: %s", deleted)
        log.info("simulator: first start - backfilling %d days of history for %d ships", self.BACKFILL_DAYS, len(self.fleet))
        t0 = time.monotonic()
        c = await self.backfill(db, days=self.BACKFILL_DAYS)
        log.info("simulator: backfill done in %.1fs: %s", time.monotonic() - t0, c)
        return True

    # ------------------------------------------------------------------ connector lifecycle
    async def run(self) -> None:
        """Main loop: 1 s real ticks of ``speed_factor`` simulated minutes each, until stopped.

        The simulated clock is published process-wide through :func:`tankerwatch.models.set_clock_offset`
        so analytics, scheduler jobs and the trading bot all work in simulated time (see models.py). The
        clock is persisted in kv ``sim:clock`` and never runs backwards across restarts. It is reset to the
        wall clock when the connector stops.
        """
        db = await get_db()
        self._db = db
        try:
            await self.ensure_backfilled(db)
            real = realnow()
            self.sim_time = real
            stored = await db.get_kv("sim:clock")
            if stored:
                try:
                    prev = datetime.fromisoformat(stored)
                    if prev.tzinfo is None:
                        prev = prev.replace(tzinfo=timezone.utc)
                    if prev > self.sim_time:
                        self.sim_time = prev
                        log.info("simulator: resuming simulated clock at %s (%.1f days ahead of wall clock)",
                                 prev.isoformat(timespec="minutes"), (prev - real).total_seconds() / 86400)
                except ValueError:
                    pass
            if self.owns_clock:
                set_clock_offset(self.sim_time - realnow())
                await self.emit_all_statics()
                await self._persist_and_publish(self.snapshot(self.sim_time), [])   # full AIS sweep: every ship at t0
                await self.emit_aircraft()
                await self._set("live", f"{len(self.fleet)} tankers, {len(self.aircraft_fleet)} aircraft, {self.speed_factor:g} fleet-min/s")
            else:
                # (Re)started while a replay owns the clock (BR-2): touching the offset or sweeping the fleet would
                # jump every reader to the simulated present and write present-day rows into the blind window.
                # Stand still until reclaim_clock().
                log.warning("simulator: started while a replay owns the clock; standing still until it is handed back")
                await self._set("live", f"{len(self.fleet)} tankers, paused: a replay owns the clock")
            await self._loop(db)
        finally:
            if self.owns_clock:
                set_clock_offset(None)

    async def _loop(self, db: Database) -> None:
        last_air = last_price = last_clock = time.monotonic()
        air_sim_accum = 0.0
        price_sim_accum = 0.0
        current_day = self.sim_time.date()
        while not self._stop.is_set():
            t0 = time.monotonic()
            if not self.owns_clock or self.speed_factor <= 0.0:
                # Paused (speed 0) or the replay owns the clock: the world stands still. While we still own
                # the clock keep it pinned at sim_time so utcnow() does not drift; when released, leave the
                # offset alone entirely (the replay sets it). Nothing is emitted and nothing is written.
                if self.owns_clock:
                    set_clock_offset(self.sim_time - realnow())
                last_air = last_price = time.monotonic()
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=self.TICK_REAL_SECONDS)
                except asyncio.TimeoutError:
                    pass
                continue
            sim_dt = self.speed_factor * 60.0 * self.TICK_REAL_SECONDS
            # aircraft are advanced in emit_aircraft (so their motion is continuous between emissions)
            dirty = self.advance_ships_only(sim_dt)
            set_clock_offset(self.sim_time - realnow())
            await self._emit_tick(dirty)
            air_sim_accum += sim_dt
            price_sim_accum += sim_dt
            now = time.monotonic()
            if now - last_air >= self.AIRCRAFT_REAL_SECONDS:
                await self.emit_aircraft(air_sim_accum)
                air_sim_accum = 0.0
                last_air = now
            if price_sim_accum >= self.PRICE_SIM_SECONDS or now - last_price >= self.PRICE_REAL_SECONDS:
                await self.emit_price_tick(price_sim_accum)
                price_sim_accum = 0.0
                last_price = now
            if self.sim_time.date() != current_day:
                current_day = self.sim_time.date()
                await self.emit_daily(datetime.combine(current_day, datetime.min.time(), tzinfo=timezone.utc))
            if now - last_clock >= 10.0:
                last_clock = now
                await db.set_kv("sim:clock", self.sim_time.isoformat())
            elapsed = time.monotonic() - t0
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=max(0.05, self.TICK_REAL_SECONDS - elapsed))
            except asyncio.TimeoutError:
                pass

    def advance_ships_only(self, sim_dt_seconds: float) -> list[SimShip]:
        """Like :meth:`advance` but leaves aircraft alone (they are advanced when emitted)."""
        dt_h = sim_dt_seconds / 3600.0
        self.sim_time = self.sim_time + timedelta(seconds=sim_dt_seconds)
        for ship in self.fleet:
            self._advance_ship(ship, dt_h)
        return [s for s in self.fleet if s.static_dirty]

    async def _emit_tick(self, dirty: list[SimShip]) -> None:
        k = self._emit_count(self.TICK_REAL_SECONDS)
        reporters = self.rng.sample(self.fleet, k) if k else []
        positions = [s.position(self.sim_time) for s in reporters]
        statics = [s.static for s in dirty]
        for s in dirty:
            s.static_dirty = False
        await self._persist_and_publish(positions, statics)

    async def test(self) -> tuple[bool, str]:
        counts = self.state_counts()
        laden = counts["LADEN_TRANSIT"] + counts["FLOATING_STORAGE"]
        return True, (f"offline simulator ready: {len(self.fleet)} tankers ({laden} laden at sea), "
                      f"{len(self.aircraft_fleet)} aircraft, seed {self.seed}, {self.speed_factor:g} fleet-min/s")


CONNECTOR_CLASS = SimulatorConnector

__all__ = ["SimulatorConnector", "CONNECTOR_CLASS", "SimShip", "SimAircraft", "Port", "VoyageState", "PriceModel",
           "SeaGraph", "SEA_GRAPH", "PORTS", "STORAGE_SPOTS", "WAYPOINTS", "EDGES", "AIRPORTS", "SIM_CLASS_TABLE",
           "haversine_nm", "bearing_deg", "destination_point"]
