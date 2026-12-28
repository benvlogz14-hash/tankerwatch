"""Every screen's script is loaded, in the right order, and every route it calls exists. No network."""
from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

os.environ.setdefault("TW_CONFIG", os.path.join(tempfile.mkdtemp(prefix="tw-wiring-"), "config.yaml"))  # never the real one

WEB = Path(__file__).resolve().parent.parent / "web"


def _index() -> str:
    return (WEB / "index.html").read_text(encoding="utf-8")


def _tags() -> list[str]:
    return [s.lstrip("./") for s in re.findall(r'<script[^>]*\bsrc="([^"]+)"', _index())]


def test_every_script_and_stylesheet_is_loaded_once():
    tags = _tags()
    scripts = {p.name for p in WEB.glob("*.js")}
    assert not sorted(scripts - set(tags)), "scripts missing from index.html"
    assert len(tags) == len(set(tags))
    styles = {s.lstrip("./") for s in re.findall(r'<link[^>]*\bhref="([^"]+\.css)"', _index())}
    assert not sorted({p.name for p in WEB.glob("*.css")} - styles), "stylesheets missing from index.html"


def test_scripts_load_in_order():
    at = {name: i for i, name in enumerate(_tags())}
    for first, then in (("app.js", "markets.js"), ("charts-interactive.js", "markets.js"), ("charts-interactive.js", "compare.js"),
                        ("charts-interactive.js", "tracker.js"), ("app.js", "simulation.js"), ("app.js", "replay.js"), ("replay.js", "simulation.js"), ("app.js", "news.js"), ("voice-input.js", "terminal.js"), ("terminal.js", "handoff.js"), ("handoff.js", "connect.js"), ("connect.js", "today.js")):
        assert at[first] < at[then], f"{first} must load before {then}"
    assert _tags()[-1] == "today.js"   # Today reads the Terminal button and every screen header, so it loads last


def test_every_route_the_screens_call_exists():
    from tankerwatch.api import create_app
    served = [(p, re.compile(re.sub(r"\{[^}]+\}", "[^/]+", p))) for p in create_app().openapi()["paths"]]
    missing = {}
    for script in sorted(WEB.glob("*.js")):
        for path in set(re.findall(r"""['"`](/api/[a-z_/-]*)""", script.read_text(encoding="utf-8"))):
            # a path ending in "/" has an id or an action added to it in the script
            if not any(rx.fullmatch(path) or (path.endswith("/") and p.startswith(path)) for p, rx in served):
                missing.setdefault(script.name, []).append(path)
    assert not missing
