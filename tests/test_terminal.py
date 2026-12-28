"""Terminal command matching, run in Node; skipped where Node is not installed."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parent.parent / "web" / "terminal.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")

CASES = {
    "Open the map.": {"do": "open", "page": "map"}, "take me back to the dashboard": {"do": "open", "page": "dashboard"},
    "Hey Terminal, can you please show me the settings page?": {"do": "open", "page": "settings"}, "fleet": {"do": "open", "page": "fleet"},
    "go to markets": {"do": "open", "page": "markets"}, "open signals": {"do": "open", "page": "signals"}, "show me the ships": {"do": "open", "page": "fleet"},
    "chart Exxon 1 year": {"do": "chart", "symbol": "XOM", "range": "1y"}, "show me Brent this month": {"do": "chart", "symbol": "BZ=F", "range": "1m"},
    "show me the Shell chart for three months": {"do": "chart", "symbol": "SHEL", "range": "3m"},
    "What's the price of Brent?": {"do": "ask", "about": "price", "symbol": "BZ=F"}, "price of oil": {"do": "ask", "about": "price", "symbol": "CL=F"},
    "how much oil is at sea": {"do": "ask", "about": "fleet"}, "what is the signal": {"do": "ask", "about": "signal"},
    "how are the accounts doing": {"do": "ask", "about": "accounts"}, "how is the bot doing": {"do": "ask", "about": "accounts"}, "status": {"do": "ask", "about": "status"},
    "track British Moon": {"do": "ship", "name": "british moon"}, "where is the tanker Front Altair": {"do": "ship", "name": "front altair"},
    "show me the news": {"do": "news", "read": False}, "news about OPEC": {"do": "news", "read": False, "topic": "opec"},
    "read me the news on Iran": {"do": "news", "read": True, "q": "iran"}, "compare floating storage": {"do": "compare", "metric": "floating_storage"},
    "start the bot": {"do": "bot", "action": "start"}, "Stop the bot!": {"do": "bot", "action": "stop"}, "large text on": {"do": "largeText", "on": True},
    "voice off": {"do": "voice", "on": False}, "Yes.": {"do": "yes"}, "cancel": {"do": "no"}, "refresh": {"do": "refresh"}, "help": {"do": "help"}, "": {"do": "nothing"},
    "buy one contract of oil": {"do": "trade"}, "should we buy oil": {"do": "trade"}, "turn on live trading": {"do": "hands-off"}, "place a trade": {"do": "trade"},
    "open the simulation": {"do": "open", "page": "simulation"}, "show me the research": {"do": "open", "page": "simulation"},
    "pause the simulation": {"do": "sim", "action": "pause"}, "resume the simulation": {"do": "sim", "action": "resume"},
    "speed up the simulation": {"do": "sim", "action": "speed", "by": 2}, "slower": {"do": "sim", "action": "speed", "by": 0.5},
    "set the speed to 200": {"do": "sim", "action": "speed", "factor": 200}, "run the simulation at 100 times speed": {"do": "sim", "action": "speed", "factor": 100},
}


def node(expr):
    out = subprocess.run(["node", "-e", f"const t=require({json.dumps(str(JS))});console.log(JSON.stringify({expr}))"], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def test_commands():
    got = node(f"{json.dumps(list(CASES))}.map(t.parse)")
    wrong = {said: g for (said, want), g in zip(CASES.items(), got) if g != want}
    assert not wrong


def test_nonsense_and_negated_commands_do_nothing():
    assert {c["do"] for c in node('["banana helicopter","do not start the bot","never run the bot"].map(t.parse)')} == {"unknown"}


def test_ship_names_survive_mishearing():
    ships = [{"mmsi": 1, "name": "BRITISH MOON"}, {"mmsi": 2, "name": "FRONT ALTAIR"}, {"mmsi": 3, "name": "FRONT ATLAS"}]
    find = lambda name: [v["mmsi"] for v in node(f"t.matchShip({json.dumps(name)},{json.dumps(ships)})")]
    assert find("british moon") == [1] and find("front") == [2, 3] and find("front altare") == [2] and find("2") == [2]
    assert find("ever given") == [] and find("") == []
