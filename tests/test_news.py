"""News reader: parsing, tagging, storage and the route. No network."""
from __future__ import annotations

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone

import httpx
import pytest

os.environ.setdefault("TW_CONFIG", os.path.join(tempfile.mkdtemp(prefix="tw-news-"), "config.yaml"))  # never the real one

from tankerwatch import api_news
from tankerwatch.config import settings
from tankerwatch.db import Database
from tankerwatch.ingest import news
from tankerwatch import replay
from tankerwatch.models import clock_offset, realnow, set_clock_offset, utcnow

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>
<item><title>OPEC+ extends output cuts &amp;amp; oil jumps</title><link>https://e.com/a?utm_source=rss&amp;id=4</link><pubDate>Mon, 28 Dec 2026 10:00:00 EST</pubDate></item>
<item><title>Olive oil prices soar</title><link>https://e.com/b</link><pubDate>Mon, 28 Dec 2026 09:00:00 GMT</pubDate></item>
<item><title>Crude falls</title><link>javascript:alert(1)</link><pubDate>Mon, 28 Dec 2026 09:00:00 GMT</pubDate></item>
<item><title>Brent slips</title><link>https://e.com/c</link><pubDate>soon</pubDate></item></channel></rss>"""


@pytest.mark.parametrize("title,lean", [
    ("OPEC+ extends oil production cuts to March", 1), ("Saudi Arabia raises oil output", -1),
    ("Houthis attack oil tanker in Red Sea", 1), ("US crude inventories fall by 5 million barrels", 1),
    ("US crude stockpiles rise more than expected", -1), ("Oil slips on weak China demand", -1),
    ("Oil demand rises to record", 1), ("OPEC will not cut oil output", 0), ("Will OPEC cut production?", 0), ("Oil steady on Monday", 0),
    ("Iran says third tanker on fire after mine strike east of Hormuz", 1), ("Two tankers suffer explosions in Hormuz", 1),
    ("Oil Gives Back War Premium After Tanker Attacks Spark Rally", 0),
])
def test_lean(title, lean):
    assert news.classify(title)["lean"] == lean


def test_relevance_and_topics():
    assert news.is_oil("Oil tanker seized near Hormuz") and not news.is_oil("Palm oil exports climb") and not news.is_oil("Water tanker crash")
    assert {"conflict", "shipping"} <= set(news.classify("Oil tanker seized near Hormuz")["topics"])


def test_feed():
    (s,) = news.parse_feed(RSS.encode(), "Test", NOW)
    assert s["title"] == "OPEC+ extends output cuts & oil jumps" and s["url"] == "https://e.com/a?id=4"
    assert s["ts"] == NOW  # 10:00 EST is 15:00 UTC, later than now, so it is capped
    with pytest.raises(ValueError):
        news.parse_feed(b'<!DOCTYPE x [<!ENTITY a "b">]><rss/>', "Test", NOW)
    atom = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Oil up</title><link href="https://e.com/z"/><updated>2026-12-28T01:00:00Z</updated></entry></feed>'
    assert news.parse_feed(atom.encode(), "T", NOW)[0]["url"] == "https://e.com/z"


def test_gdelt():
    rows = [{"title": "Oil prices rise , says OPEC", "url": "https://e.com/1", "domain": "e.com", "seendate": "20261228T101500Z"},
            {"title": "Oil", "url": "https://e.com/2", "seendate": "bad"}, {"title": None, "url": None, "seendate": "20261228T101500Z"}]
    (s,) = news.parse_gdelt({"articles": rows}, NOW)
    assert s["title"] == "Oil prices rise, says OPEC" and s["ts"].hour == 10
    assert news.parse_gdelt({}, NOW) == news.parse_gdelt([], NOW) == []


def story(url, title, age_h=1.0):
    return {"url": url, "title": title, "source": "T", "ts": realnow() - timedelta(hours=age_h), **news.classify(title)}


def test_store_poll_and_route(tmp_path, monkeypatch):
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()

        async def fake_db():
            return db
        monkeypatch.setattr(news, "get_db", fake_db)
        monkeypatch.setattr(api_news, "get_db", fake_db)
        try:
            assert (await api_news.get_news(hours=48, topic=None, q=""))["stale"]
            a, b = story("https://e.com/1", "Oil tanker seized"), story("https://f.com/9", "OIL TANKER SEIZED")
            assert await news.store(db, [a, a, b]) == 1  # same link and same headline both count once
            await news.store(db, [story("https://e.com/old", "Oil in 1990", 24 * 40)])
            assert len(await news.recent(db, 24 * 365)) == 1
            assert await news.recent(db, topic="opec") == [] and len(await news.recent(db, topic="conflict", text="SEIZED")) == 1

            feed = RSS.replace("Mon, 28 Dec 2026 10:00:00 EST", realnow().strftime("%a, %d %b %Y %H:%M:%S GMT"))

            def answer(req):
                return httpx.Response(200, text=feed) if req.url.host == "oilprice.com" else httpx.Response(503)
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
                conn = news.NewsConnector()
                assert await conn.poll(c) == 1
                assert "GDELT" in conn.status.detail and conn.status.state == "live"
                await conn.poll(c)
                assert "GDELT" not in conn.status.detail  # not asked again so soon
            out = await api_news.get_news(hours=48, topic=None, q="")
            assert not out["stale"] and out["lean"]["up"] == 2 and out["stories"][0]["topics"]
            async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))) as c:
                with pytest.raises(RuntimeError):
                    await news.NewsConnector().poll(c)
        finally:
            await db.close()
    asyncio.run(go())


def test_replay_hides_later_news(tmp_path, monkeypatch):
    """With the clock set back 10 days, the route and recent() show only the story from 12 days ago, never the later ones."""
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()

        async def fake_db():
            return db
        monkeypatch.setattr(api_news, "get_db", fake_db)
        try:
            rows = [story("https://e.com/12", "Oil tanker seized twelve days ago", 24 * 12), story("https://e.com/5", "OPEC cuts oil output five days ago", 24 * 5),
                    story("https://e.com/0", "Brent crude rises today", 1)]
            assert await news.store(db, rows) == 3
            await db.set_kv("news:checked", news._stamp(realnow()))
            before = await api_news.get_news(hours=24 * 14, topic=None, q="")
            assert len(before["stories"]) == 3 and not before["stale"] and not before["replay"]
            set_clock_offset(timedelta(days=-10))
            try:
                clock = utcnow()
                out = await api_news.get_news(hours=24 * 3, topic=None, q="")
                assert [s["title"] for s in out["stories"]] == ["Oil tanker seized twelve days ago"]
                assert all(datetime.fromisoformat(s["ts"]) <= clock for s in out["stories"])
                assert datetime.fromisoformat(out["checked"]) <= clock + timedelta(seconds=1) and not out["stale"]   # shown as of the replay clock
                assert datetime.fromisoformat(out["clock"]) <= clock + timedelta(seconds=1)
                assert len((await api_news.get_news(hours=24 * 30, topic=None, q=""))["stories"]) == 1  # the widest window: still nothing later
                assert len(await news.recent(db, 24 * 365)) == 1 and await news.recent(db, 24) == []   # windows end at the replay clock
            finally:
                set_clock_offset(None)
            assert len((await api_news.get_news(hours=24 * 14, topic=None, q=""))["stories"]) == 3    # the clock is back: all visible again
        finally:
            await db.close()
    asyncio.run(go())
    assert clock_offset() == timedelta(0)


def test_connector_does_not_poll_during_replay(tmp_path, monkeypatch, caplog):
    asked = []

    def answer(req):
        asked.append(req.url.host)
        return httpx.Response(503)

    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()

        async def fake_db():
            return db
        monkeypatch.setattr(news, "get_db", fake_db)
        try:
            monkeypatch.setattr(replay, "current_id", lambda: "rp-test")
            assert news.replay_active()
            caplog.set_level("INFO", logger="tankerwatch.news")
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
                conn = news.NewsConnector()
                assert await conn.poll(c) == 0 and conn._held and "replay" in conn.status.detail
            assert asked == [] and await db.get_kv("news:checked") is None and "replay active" in caplog.text
            monkeypatch.setattr(replay, "current_id", lambda: None)
            async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
                with pytest.raises(RuntimeError):      # back to normal: the sources are asked again (all fail in this test)
                    await conn.poll(c)
            assert asked and not conn._held
        finally:
            await db.close()
    asyncio.run(go())


def test_no_pruning_during_replay(tmp_path, monkeypatch):
    async def go():
        db = await Database(tmp_path / "t.sqlite").connect()
        try:
            monkeypatch.setattr(replay, "current_id", lambda: "rp-test")
            assert await news.store(db, [story("https://e.com/old", "Oil in the old days", 24 * 40)]) == 1
            assert await news.store(db, [story("https://e.com/new", "Oil today", 1)]) == 1
            assert len(await news.recent(db, 24 * 365)) == 2                  # the 40-day-old row survived two stores
            monkeypatch.setattr(replay, "current_id", lambda: None)
            await news.store(db, [])
            assert [r["title"] for r in await news.recent(db, 24 * 365)] == ["Oil today"]   # pruned once the replay is over
        finally:
            await db.close()
    asyncio.run(go())


def test_unchanged_feed_is_not_sent_twice():
    asked = []

    def answer(req):
        asked.append(req.headers.get("if-none-match"))
        return httpx.Response(304) if asked[-1] == '"v1"' else httpx.Response(200, text="hello", headers={"ETag": '"v1"'})

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as c:
            conn = news.NewsConnector()
            return [await conn._get(c, "https://e.com/feed") for _ in range(2)]
    assert asyncio.run(go()) == [b"hello", b"hello"] and asked == [None, '"v1"']


def test_feed_encodings():
    item = "<rss><channel><item><title>Le p\u00e9trole: crude oil rises</title><link>https://e.com/p</link><pubDate>%s</pubDate></item></channel></rss>" % NOW.strftime("%a, %d %b %Y %H:%M:%S GMT")
    for enc in ("ISO-8859-1", "UTF-8", "UTF-16"):
        (s,) = news.parse_feed(f'<?xml version="1.0" encoding="{enc}"?>{item}'.encode(enc), "T", NOW)
        assert "p\u00e9trole" in s["title"]
    with pytest.raises(ValueError):
        news.parse_feed('<!DOCTYPE x [<!ENTITY a "b">]><rss/>'.encode("utf-16"), "T", NOW)


def test_huge_answer_is_cut_off(monkeypatch):
    monkeypatch.setattr(news, "MAX_BYTES", 1000)
    sent = []

    async def body():
        for _ in range(100):
            sent.append(1)
            yield b"x" * 500

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body()))) as c:
            await news.NewsConnector()._get(c, "https://e.com/feed")
    with pytest.raises(ValueError):
        asyncio.run(go())
    assert len(sent) < 10


def test_bad_poll_setting_falls_back(monkeypatch):
    monkeypatch.setitem(settings.data, "connectors", {"news": {"poll_seconds": "15m"}})
    assert news.NewsConnector().poll_seconds == 900
