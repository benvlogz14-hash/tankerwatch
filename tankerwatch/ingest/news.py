"""Oil news: polls free sources, keeps the oil stories, and tags each headline. No API key and no AI calls.

Sources are the GDELT 2.0 article search plus RSS feeds. Only the headline, link, outlet and time are stored.
The lean is a keyword guess about the headline (+1 points to higher oil prices, -1 to lower). It is shown to people
and is NOT part of the trading signal. Times are real ones: news does not follow the simulator's clock.

Replay (SPEC "Replay training mode", docs/REPLAY.md): every READ is capped at the replay clock. ``recent()`` ages
against ``models.realnow_capped()`` and never returns a row with ``ts > models.read_cap()``; the connector does
not poll live feeds while a replay owns the clock (it would write real, future-dated rows into the database the
trader is reading) and ``store()`` does not prune while a replay runs, so no row a replay still needs is deleted.
Housekeeping (the ``news:checked`` stamp, the poll cadence, GDELT's rate limit) stays on the wall clock.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx

from ..bus import bus
from ..config import settings
from ..db import Database, get_db
from ..models import clock_offset, read_cap, realnow, realnow_capped
from .base import Connector

log = logging.getLogger("tankerwatch.news")

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_QUERY = '("crude oil" OR "oil prices" OR "oil tanker" OR OPEC) sourcelang:english'
FEEDS: dict[str, str] = {
    "EIA": "https://www.eia.gov/rss/todayinenergy.xml",
    "OilPrice.com": "https://oilprice.com/rss/main",
}
HEADERS = {"User-Agent": "TankerWatch/0.1"}
MAX_BYTES = 3_000_000
KEEP_DAYS = 30
GDELT_EVERY = timedelta(minutes=30)      # GDELT turns away callers who ask often, so it is asked less than the feeds
REPLAY_RETRY_SECONDS = 30.0              # how soon the connector looks again while a replay holds it off


def replay_active() -> bool:
    """True while a replay session owns the clock (``tankerwatch.replay.current_id()``); never raises."""
    try:
        from .. import replay
        return replay.current_id() is not None
    except Exception:  # noqa: BLE001 - replay module optional / import cycle during start-up
        return False


def _capped() -> bool:
    """True when the wall clock must not be trusted: a replay runs, or the app clock is behind real time."""
    return replay_active() or clock_offset() < timedelta(0)

_OIL = re.compile(r"\b(oil|crude|brent|wti|opec\+?|petroleum|tankers?|refiner(?:y|ies)|barrels?|bpd|diesel|gasoline|jet fuel|hormuz)\b", re.I)
_NOT_OIL = re.compile(r"\b((?:olive|palm|cooking|vegetable|essential|coconut|fish|seed|sunflower|hair|motor|soybean) oils?|(?:water|milk|air|aerial|fuel) tankers?)\b", re.I)

TOPICS: dict[str, re.Pattern[str]] = {k: re.compile(v, re.I) for k, v in {
    "opec": r"\bopec\+?|\bsaudi|\baramco|\bquotas?\b",
    "conflict": r"\b(attack\w*|missiles?|drones?|strikes?|houthis?|war|seiz\w+|hijack\w*|hormuz|red sea|bab el.mandeb|blockade|ceasefire|truce)\b",
    "sanctions": r"\bsanction\w*|\bprice cap\b|\bshadow fleet\b|\bembargo\b",
    "stocks": r"\b(inventor(?:y|ies)|stockpiles?|stocks (?:rise|fall|drop|build|draw)|\beia\b|strategic petroleum reserve|\bspr\b|cushing)\b",
    "outage": r"\b(outages?|shut(?:s|down|ting|-in)?|force majeure|explosions?|fire|leaks?|spills?|pipelines?|hurricanes?|storms?)\b",
    "shipping": r"\b(tankers?|vlccs?|freight|shipping|canal|ports?|vessels?|loadings?|exports?)\b",
    "demand": r"\b(demand|recession|consumption|imports?|economy|growth|china)\b",
}.items()}

# Checked against the whole headline; matches add up. Rough on purpose, and labelled as a guess in the app.
_LEAN: tuple[tuple[int, re.Pattern[str]], ...] = tuple((s, re.compile(p, re.I)) for s, p in (
    (1, r"\b(cut|cuts|cutting|curb\w*|reduc\w+|extend\w*)\b.{0,30}\b(output|production|supply|quotas?|exports?)\b"),
    (1, r"\b(output|production|supply) (cuts?|curbs?)\b"),
    (1, r"\b(attack\w*|missiles?|seiz\w+|hijack\w*|blockade|houthis?)\b"),
    (1, r"\b(tankers?|ships?|vessels?|hormuz)\b.{0,40}\b(struck|hit by|mines?|explosions?|on fire|ablaze)\b|\b(explosions?|mines?)\b.{0,30}\b(tankers?|hormuz)\b"),
    (1, r"\b(new|fresh|more|tight\w+|impos\w+) .{0,20}sanctions?\b|\bembargo\b"),
    (1, r"\b(outages?|force majeure|shut-?in|shuts? down|shutdown)\b"),
    (1, r"\b(inventor(?:y|ies)|stockpiles?|crude stocks|oil stocks) .{0,25}\b(fall|falls|fell|drop\w*|declin\w+|draw\w*|shrink\w*)\b"),
    (1, r"\bdemand .{0,25}\b(rise|rises|rising|grow\w*|surg\w+|strong\w*|record|rebound\w*)\b|\b(strong|rising|record) .{0,12}demand\b"),
    (-1, r"\b(rais\w+|increas\w+|boost\w*|hik\w+|ramp\w*|unwind\w*|restor\w+)\b.{0,30}\b(output|production|supply|quotas?|exports?)\b"),
    (-1, r"\b(oversuppl\w+|glut|surplus)\b"),
    (-1, r"\b(inventor(?:y|ies)|stockpiles?|crude stocks|oil stocks) .{0,25}\b(rise|rises|rose|build\w*|jump\w*|climb\w*|swell\w*|grow\w*)\b"),
    (-1, r"\bdemand .{0,25}\b(fall|falls|fell|weak\w*|slow\w*|drop\w*|slump\w*|declin\w+|worr\w+|fears?)\b|\b(weak\w*|slowing|falling|lower) .{0,12}demand\b"),
    (-1, r"\b(ceasefire|truce|peace (?:deal|talks))\b"),
    (-1, r"\b(eas\w+|lift\w*|waiv\w+) .{0,20}sanctions?\b"),
))
_UNSURE = re.compile(r"\b(no|not|never|without|denies|denied|avoid\w*|avert\w*|unlikely|gives? back|gave back|pares?|despite)\b|n't\b|\?", re.I)


# ---- reading headlines ----
def is_oil(title: str) -> bool:
    return bool(_OIL.search(_NOT_OIL.sub(" ", title)))


def classify(title: str) -> dict[str, Any]:
    """Topics and lean of one headline. A negated or question headline gets no lean: keywords cannot read those."""
    total = 0 if _UNSURE.search(title) else sum(s for s, p in _LEAN if p.search(title))
    return {"topics": [k for k, p in TOPICS.items() if p.search(title)], "lean": (total > 0) - (total < 0)}


def clean_title(text: Optional[str]) -> str:
    plain = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    plain = re.sub(r"\s+([,.;:!?%'’])", r"\1", " ".join(plain.split()))  # GDELT puts spaces before punctuation
    return plain[:300]


def clean_url(url: Optional[str]) -> Optional[str]:
    """Web links only, without tracking parameters, so the same story is stored once."""
    try:
        p = urlsplit((url or "").strip())
        if p.scheme not in ("http", "https") or not p.hostname:
            return None
    except ValueError:
        return None
    query = "&".join(q for q in p.query.split("&") if q and not re.match(r"(utm_\w+|fbclid|gclid|cmpid)=", q, re.I))
    return urlunsplit((p.scheme, p.netloc, p.path, query, ""))


def _story(title: Optional[str], url: Optional[str], source: str, ts: Optional[datetime], now: datetime) -> Optional[dict[str, Any]]:
    title, link = clean_title(title), clean_url(url)
    if not title or not link or ts is None or not is_oil(title):
        return None
    ts = min(ts, now)  # some feeds post-date stories
    return {"url": link, "title": title, "source": source[:80], "ts": ts, **classify(title)}


def parse_gdelt(payload: Any, now: datetime) -> list[dict[str, Any]]:
    out = []
    for a in (payload.get("articles") or []) if isinstance(payload, dict) else []:
        try:
            ts = datetime.strptime(a.get("seendate") or "", "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        out.append(_story(a.get("title"), a.get("url"), a.get("domain") or "GDELT", ts, now))
    return [s for s in out if s]


def _feed_time(text: Optional[str]) -> Optional[datetime]:
    text = re.sub(r"\bE[SD]T$", lambda m: {"EST": "-0500", "EDT": "-0400"}[m[0]], (text or "").strip())
    for parse in (parsedate_to_datetime, lambda t: datetime.fromisoformat(t.replace("Z", "+00:00"))):
        try:
            ts = parse(text)
            return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
    return None


def parse_feed(data: bytes, source: str, now: datetime) -> list[dict[str, Any]]:
    """RSS 2.0 or Atom, as raw bytes so the feed's own encoding is honoured. Feeds with their own entity definitions are refused (they can be used to exhaust memory)."""
    if b"<!ENTITY" in data.replace(b"\0", b"").upper():          # the replace also catches UTF-16
        raise ValueError("feed defines XML entities")
    out = []
    for item in ET.fromstring(data.lstrip()).iter():
        if item.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        f: dict[str, str] = {}
        for c in item:
            name = c.tag.rsplit("}", 1)[-1]
            f.setdefault(name, (c.text or "").strip() or c.get("href", ""))
        out.append(_story(f.get("title"), f.get("link"), source, _feed_time(f.get("pubDate") or f.get("published") or f.get("updated")), now))
    return [s for s in out if s]


# ---- storage (own table) ----
async def ensure_table(db: Database) -> None:
    await db.conn.execute("CREATE TABLE IF NOT EXISTS news (url TEXT PRIMARY KEY, ts TEXT, title TEXT, source TEXT, topics TEXT, lean INTEGER)")
    await db.conn.execute("CREATE INDEX IF NOT EXISTS ix_news_ts ON news(ts)")
    await db.conn.commit()


def _stamp(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat(timespec="seconds")


async def store(db: Database, stories: Iterable[dict[str, Any]]) -> int:
    """Save new stories; returns how many were new. The same headline from another outlet within two days counts once."""
    await ensure_table(db)
    new = 0
    for s in stories:
        near = (_stamp(s["ts"] - timedelta(days=2)), _stamp(s["ts"] + timedelta(days=2)))
        cur = await db.conn.execute(
            """INSERT OR IGNORE INTO news SELECT ?,?,?,?,?,? WHERE NOT EXISTS
               (SELECT 1 FROM news WHERE ts BETWEEN ? AND ? AND lower(title)=lower(?))""",
            (s["url"], _stamp(s["ts"]), s["title"], s["source"], ",".join(s["topics"]), s["lean"], *near, s["title"]))
        new += max(cur.rowcount, 0)
    if not _capped():   # never prune while a replay runs: it may still need rows older than KEEP_DAYS real days
        await db.conn.execute("DELETE FROM news WHERE ts<?", (_stamp(realnow() - timedelta(days=KEEP_DAYS)),))
    await db.conn.commit()
    return new


async def recent(db: Database, hours: float = 48, topic: Optional[str] = None, text: str = "", limit: int = 200) -> list[dict[str, Any]]:
    """Stories of the last ``hours`` as of the capped clock: during a replay nothing after the replay clock is returned."""
    await ensure_table(db)
    cur = await db.conn.execute(
        "SELECT * FROM news WHERE ts>=? AND ts<=? AND (? IS NULL OR instr(','||topics||',', ','||?||',')) AND instr(lower(title), lower(?)) "
        "ORDER BY ts DESC LIMIT ?",
        (_stamp(realnow_capped() - timedelta(hours=hours)), _stamp(read_cap()), topic, topic, text, limit))
    return [{**dict(r), "topics": [t for t in r["topics"].split(",") if t]} for r in await cur.fetchall()]


# ---- connector ----
class NewsConnector(Connector):
    name = "news"
    kind = "news"

    def __init__(self) -> None:
        super().__init__()
        self._gdelt_after: Optional[datetime] = None
        self._held = False                                                # last poll skipped because a replay ran
        self._last: dict[str, tuple[dict[str, str], bytes]] = {}   # per address: headers to send, and the answer to reuse on "not modified"

    @property
    def poll_seconds(self) -> float:
        try:
            wanted = float(settings.get("connectors.news.poll_seconds", 900) or 900)
        except (TypeError, ValueError):
            wanted = 900.0
        return max(300.0, wanted)  # be polite to free services

    async def _get(self, client: httpx.AsyncClient, url: str, params: Optional[dict[str, Any]] = None) -> bytes:
        marks, old = self._last.get(url, ({}, None))
        async with client.stream("GET", url, params=params, headers=marks, timeout=30, follow_redirects=True) as r:
            if old is not None and r.status_code == 304:
                return old
            r.raise_for_status()
            body = bytearray()
            async for chunk in r.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ValueError("answer too large")
            marks = {k: r.headers[h] for k, h in (("If-None-Match", "etag"), ("If-Modified-Since", "last-modified")) if h in r.headers}
        if marks:
            self._last[url] = (marks, bytes(body))
        return bytes(body)

    async def fetch(self, client: httpx.AsyncClient) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """All sources at once; one that fails is reported and does not stop the others."""
        now = realnow()

        async def gdelt() -> list[dict[str, Any]]:
            r = await self._get(client, GDELT_URL, {"query": GDELT_QUERY, "mode": "artlist", "format": "json",
                                                    "maxrecords": 100, "timespan": "1d", "sort": "datedesc"})
            return parse_gdelt(json.loads(r), now)

        async def feed(source: str, url: str) -> list[dict[str, Any]]:
            return parse_feed(await self._get(client, url), source, now)

        jobs = {s: feed(s, u) for s, u in FEEDS.items()}
        if self._gdelt_after is None or now >= self._gdelt_after:
            self._gdelt_after = now + GDELT_EVERY
            jobs["GDELT"] = gdelt()
        self._asked = len(jobs)
        results = await asyncio.gather(*jobs.values(), return_exceptions=True)
        stories, errors = [], {}
        for source, r in zip(jobs, results):
            if isinstance(r, Exception):
                errors[source] = f"{type(r).__name__}: {r}"[:160]
            elif isinstance(r, BaseException):
                raise r
            else:
                stories += r
        return stories, errors

    async def poll(self, client: httpx.AsyncClient) -> int:
        """One round of all sources. Returns the number of new stories; 0 without asking anyone while a replay runs."""
        self._held = replay_active()
        if self._held:
            log.info("news: replay active, live feeds not polled (the trader must see nothing after the replay clock)")
            self.status.detail = "paused while a replay runs"
            await bus.publish("status", self.status)
            return 0
        stories, errors = await self.fetch(client)
        if len(errors) == self._asked:
            raise RuntimeError("no news source answered; " + "; ".join(errors.values()))
        db = await get_db()
        new = await store(db, stories)
        await db.set_kv("news:checked", _stamp(realnow()))
        self.mark_live(new)
        self.status.detail = f"{new} new stories" + (f" · not answering: {', '.join(errors)}" if errors else "")
        await bus.publish("status", self.status)
        if new:
            await bus.publish("news", {"new": new})
        return new

    async def run(self) -> None:
        async with httpx.AsyncClient(headers=HEADERS) as client:
            while not self._stop.is_set():
                await self.poll(client)
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=min(self.poll_seconds, REPLAY_RETRY_SECONDS) if self._held else self.poll_seconds)
                except asyncio.TimeoutError:
                    pass

    async def test(self) -> tuple[bool, str]:
        async with httpx.AsyncClient(headers=HEADERS) as client:
            stories, errors = await self.fetch(client)
        bad = f"; not answering: {', '.join(errors)}" if errors else ""
        return len(errors) < self._asked, f"{len(stories)} oil stories found{bad}"


CONNECTOR_CLASS = NewsConnector
