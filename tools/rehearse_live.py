"""Dress rehearsal for the ship feed, without a key: a pretend AISStream server sends thousands of made-up ships to the real app in Live mode.

It uses its own temporary folder, so nothing made up can reach the real database.
Tried on purpose: ordinary traffic, broken messages, a dropped connection in the middle, ships that are not tankers.
    python tools/rehearse_live.py [seconds] [messages per second]
Exit code 0 = everything worked.
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT, FEED = 8793, 8794
TANKERS, OTHERS = 1500, 6000
CHILD = (
    "import sys, runpy; sys.path.insert(0, {root!r});"
    "from tankerwatch.ingest import aisstream as a;"
    "a.AISStreamConnector.url = 'ws://127.0.0.1:{feed}';"
    "sys.argv = ['app.py', '--headless'];"
    "runpy.run_path({app!r}, run_name='__main__')"
)
seen = {"connections": 0, "sent": 0, "keys_ok": 0, "dropped": 0}


def ship(i: int) -> dict:
    rnd = random.Random(i)
    tanker = i < TANKERS
    hormuz = i % 50 == 0
    return {
        "mmsi": 200000000 + i, "tanker": tanker, "name": f"REHEARSAL {i}",
        "lat": rnd.uniform(25.5, 27) if hormuz else rnd.uniform(-50, 60),
        "lon": rnd.uniform(55, 57) if hormuz else rnd.uniform(-170, 170),
        "speed": rnd.choice([0, 0.1, 11, 12.5, 14]), "course": rnd.uniform(0, 359),
        "length": rnd.choice([183, 250, 274, 333]), "draught": rnd.uniform(8, 21),
    }


def message(s: dict, static: bool) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f000 +0000 UTC")
    meta = {"MMSI": s["mmsi"], "ShipName": s["name"], "latitude": s["lat"], "longitude": s["lon"], "time_utc": now}
    if static:
        body = {"UserID": s["mmsi"], "ImoNumber": 9000000 + s["mmsi"] % 900000, "Name": s["name"], "Type": 80 if s["tanker"] else 70,
                "Dimension": {"A": s["length"] - 30, "B": 30, "C": 22, "D": 22}, "MaximumStaticDraught": round(s["draught"], 1),
                "Destination": "FUJAIRAH", "Eta": {"Month": 1, "Day": 5, "Hour": 12, "Minute": 0}}
        return json.dumps({"MessageType": "ShipStaticData", "MetaData": meta, "Message": {"ShipStaticData": body}})
    body = {"UserID": s["mmsi"], "Latitude": s["lat"], "Longitude": s["lon"], "Sog": s["speed"], "Cog": s["course"],
            "TrueHeading": int(s["course"]), "NavigationalStatus": 0 if s["speed"] > 1 else 1}
    return json.dumps({"MessageType": "PositionReport", "MetaData": meta, "Message": {"PositionReport": body}})


BROKEN = ["not json", "{}", '{"MessageType":"PositionReport"}', '{"MessageType":"PositionReport","MetaData":{"MMSI":1,"latitude":999,"longitude":0},"Message":{}}']


async def serve(ws, rate: int) -> None:
    seen["connections"] += 1
    first = seen["connections"] == 1
    ask = json.loads(await asyncio.wait_for(ws.recv(), 10))
    seen["keys_ok"] += ask.get("APIKey") == "rehearsal-key"
    ships = [ship(i) for i in range(TANKERS + OTHERS)]
    began = time.monotonic()
    n = 0
    while True:
        for _ in range(max(1, rate // 10)):
            s = random.choice(ships)
            try:
                await ws.send(random.choice(BROKEN) if n % 500 == 499 else message(s, n % 3 == 0))
            except Exception:  # noqa: BLE001  the app hung up: the rehearsal is over
                return
            n += 1
            seen["sent"] += 1
        if first and time.monotonic() - began > 12:
            seen["dropped"] += 1
            await ws.close()
            return
        await asyncio.sleep(max(0.0, began + n / rate - time.monotonic()))


def get(path: str) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=15) as r:
        return json.load(r)


def memory_mb(pid: int) -> float:
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * 4096 / 1e6
    except (OSError, ValueError, IndexError):
        return 0.0


async def main(seconds: int, rate: int) -> int:
    import websockets

    folder = tempfile.mkdtemp(prefix="tw-rehearsal-")
    env = {**os.environ, "TW_CONFIG": folder + "/config.yaml", "TW_APP__DATA_DIR": folder, "TW_KEYS__AISSTREAM": "rehearsal-key",
           "TW_APP__PORT": str(PORT), "TW_DATA_MODE": "live", "PYTHONIOENCODING": "utf-8"}
    log = open(folder + "/log.txt", "wb")
    child = CHILD.format(root=str(ROOT), feed=FEED, app=str(ROOT / "app.py"))
    async with websockets.serve(lambda ws: serve(ws, rate), "127.0.0.1", FEED):
        app = subprocess.Popen([sys.executable, "-c", child], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            slowest = 0.0
            sizes = []
            for _ in range(seconds):
                await asyncio.sleep(1)
                try:
                    t = time.monotonic()
                    await asyncio.to_thread(get, "/api/status")
                    slowest = max(slowest, time.monotonic() - t)
                    sizes.append(memory_mb(app.pid))
                except OSError:
                    pass
            status, vessels, cargo, feeds = [await asyncio.to_thread(get, p) for p in ("/api/status", "/api/vessels?limit=5000", "/api/cargo/summary", "/api/connectors")]
        finally:
            app.terminate()
            app.wait(20)
    ship_feed = next(c for c in feeds["connectors"] if c["name"] == "aisstream")
    made_up = [v for v in vessels if str(v.get("name", "")).startswith("REHEARSAL")]
    checks = {
        "the key was sent": seen["keys_ok"] >= 1,
        "came back by itself after a dropped connection": seen["dropped"] == 1 and seen["connections"] >= 2 and ship_feed["state"] == "live",
        "ships are on the map": len(made_up) > 100,
        "only tankers are kept": all(v["mmsi"] - 200000000 < TANKERS for v in made_up),
        "ships are seen in Hormuz": any(24 < v["lat"] < 28 and 54 < v["lon"] < 58 for v in made_up),
        "cargo is estimated": cargo["vessels_with_estimate"] > 100 and cargo["laden_bbl"] > 0,
        "the app stays quick (under 2 seconds)": bool(sizes) and slowest < 2,
        "broken messages do no harm": "Traceback" not in Path(folder, "log.txt").read_text(errors="replace"),
        "it really was Live mode": status["data_mode"] == "live",
    }
    for name, ok in checks.items():
        print("OK  " if ok else "FAIL", name)
    print(f"{seen['sent']:,} messages, {len(made_up):,} tankers, memory {sizes[0] if sizes else 0:.0f} to {sizes[-1] if sizes else 0:.0f} MB")
    print("log     ", folder + "/log.txt")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 50, int(sys.argv[2]) if len(sys.argv) > 2 else 300)))
