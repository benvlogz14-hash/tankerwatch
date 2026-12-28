"""Try the Markets and Compare screens on made-up data, without the rest of the app.

    python tools/preview_markets_compare.py            then open http://127.0.0.1:8799

Uses its own throwaway database and config, so it never touches yours.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import random
import sys
import tempfile
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="tankerwatch-preview-"))
for name in [k for k in os.environ if k.startswith("TW_")]:
    del os.environ[name]
os.environ["TW_CONFIG"] = str(TMP / "config.yaml")
(TMP / "config.yaml").write_text(json.dumps({"data_mode": "simulation", "app": {"data_dir": str(TMP)}}))  # JSON is valid YAML
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402
from fastapi import FastAPI, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import HTMLResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from tankerwatch import api_compare, api_markets  # noqa: E402
from tankerwatch.analytics import compare, markets  # noqa: E402
from tankerwatch.bus import bus  # noqa: E402
from tankerwatch.db import get_db  # noqa: E402
from tankerwatch.models import PricePoint, RegionStats, Signal, utcnow  # noqa: E402

PAGE = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>TankerWatch preview</title>
<link rel="stylesheet" href="/markets-compare.css">
<style>html{font-size:13.5px}body{margin:0;background:#008080;padding:14px;height:100vh;box-sizing:border-box}
.win{height:100%;display:flex;flex-direction:column;background:#C0C0C0;border:2px solid;border-color:#fff #808080 #808080 #fff}
.bar{background:linear-gradient(90deg,#000080,#1084D0);color:#fff;font:bold 13px Tahoma,Verdana,sans-serif;padding:5px 8px}
nav{padding:4px 8px}nav a{font:13.5px Tahoma,Verdana,sans-serif;color:#000;margin-right:14px}#screen{flex:1;min-height:0}</style>
<div class="win"><div class="bar" id="bar"></div><nav><a href="#markets">Markets</a><a href="#compare">Compare</a></nav><div id="screen"></div></div>
<script src="/charts-interactive.js"></script><script src="/markets.js"></script><script src="/compare.js"></script>
<script>
let current;
function go(){if(current)current.unmount();current=TWScreens[location.hash.slice(1)]||TWScreens.markets;
 document.getElementById('bar').textContent=current.title+' (preview, made-up data)';current.mount(document.getElementById('screen'))}
addEventListener('hashchange',go);go();
const ws=new WebSocket('ws://'+location.host+'/ws');ws.onmessage=e=>{const m=JSON.parse(e.data);current.onMessage(m.topic,m.data)};
</script></html>"""


async def seed() -> None:
    """60 days of fleet numbers with a planted pattern: more oil at sea around days when WTI fell."""
    db, rng = await get_db(), random.Random(3)
    await markets.ensure_simulated(db)
    returns = await compare.oil_returns(db, 60)
    now, level, stats = utcnow(), 1.24e9, []
    for back in range(60 * 24, -1, -1):
        ts = now - timedelta(hours=back)
        move = returns.get(ts.date().isoformat(), 0)
        level += rng.gauss(0, 1.5e6) + (1.24e9 - level) * 0.01
        total = level - move * 9e6 + 8e6 * math.sin(ts.hour / 24 * 2 * math.pi)
        for region, share, ships in (("Persian Gulf", 0.4, 150), ("West Africa", 0.2, 70), ("US Gulf", 0.25, 110), ("North Sea", 0.15, 60)):
            stats.append(RegionStats(region=region, ts=ts, vessels=ships + rng.randint(-4, 4), laden_vessels=ships // 2, laden_bbl=total * share,
                                     floating_storage_bbl=total * share * 0.07, loadings_bbl_per_day=4e7 * share * rng.uniform(0.9, 1.1),
                                     avg_laden_speed_kn=12 + rng.gauss(0, 0.2)))
        await db.record_aircraft_count(ts, int(9000 + 2500 * math.sin((ts.hour - 9) / 24 * 2 * math.pi) + rng.gauss(0, 200)))
    await db.add_region_stats(stats)
    value = 0.0
    for back in range(120, -1, -1):
        value = 0.85 * value + rng.gauss(0, 0.3)
        direction = "long" if value > 0.35 else "short" if value < -0.35 else "flat"
        await db.add_signal(Signal(ts=now - timedelta(days=back, minutes=5), name="composite", value=value, direction=direction))
    down = sorted(returns, key=returns.get)[:4]
    for d, label in zip(down, ("bad day", "OPEC meeting", "bad day", "bad day")):
        await compare.set_tag(db, d, label)


async def tick() -> None:
    db, rng = await get_db(), random.Random()
    price = (await db.latest_price("CL=F")).close
    while True:
        await asyncio.sleep(2)
        old, price = price, price * math.exp(rng.gauss(0, 0.0006))
        bar = PricePoint(symbol="CL=F", ts=utcnow(), open=old, high=max(old, price), low=min(old, price), close=price, source="sim:5m")
        await db.add_prices([bar])
        await bus.publish("price", bar)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await seed()
    db = await get_db()
    feed = markets.SimEquityFeed(db)
    await feed.start()
    task = asyncio.create_task(tick())
    yield
    task.cancel()
    await feed.stop()
    await db.close()


app = FastAPI(lifespan=lifespan)
app.include_router(api_markets.router)
app.include_router(api_compare.router)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return PAGE


@app.websocket("/ws")
async def ws(sock: WebSocket) -> None:
    await sock.accept()
    q = bus.queue({"price"})
    try:
        while True:
            topic, data = await q.get()
            await sock.send_json({"topic": topic, "data": data.model_dump(mode="json")})
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.drop_queue(q)


app.mount("/", StaticFiles(directory=ROOT / "web"))

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 8799, log_level="warning")
