"""Checks the Paper Desk's pure helpers with Node; skipped where Node is not installed."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).resolve().parent.parent / "web" / "paperdesk.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node not installed")


def js(expr: str):
    out = subprocess.run(["node", "-e", f"const d=require({json.dumps(str(JS))});console.log(JSON.stringify({expr}))"],
                         capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


def test_quantity_must_be_a_positive_whole_number():
    assert js("['1',' 12 '].map(d.parseQty)") == [1, 12]
    assert all(isinstance(x, str) for x in js("['','0','-1','1.5','abc','1e9'].map(d.parseQty)"))


def test_only_the_paper_broker_counts_as_paper():
    assert js("[null,{},{broker:'alpaca'},{broker:'ibkr'},{broker:'paper'}].map(d.isPaper)") == [False] * 4 + [True]


def test_preview_uses_the_contract_size():
    assert js("d.preview('CL=F',0,1,71.4)") == "1 contract, worth about $71,400. You are flat; buying makes you long 1, selling short 1."
    assert "$7,140" in js("d.preview('MCL=F',0,1,71.4)")
    assert js("d.preview('USO',5,5,null)") == "5 shares. You are long 5; buying makes you long 10, selling flat."


def test_money_and_newest():
    assert js("[d.money(-1234.6),d.money(50,true),d.money(-0.2,true),d.money(null)]") == ["-$1,235", "+$50", "$0", "–"]
    assert js("d.newest([{ts:'2026-01-01'},{ts:'2026-01-03'},{ts:'2026-01-02'}],2).map(x=>x.ts)") == ["2026-01-03", "2026-01-02"]


def test_never_borrow():
    def why(symbol, side, qty, positions, price, equity=100000):
        return js(f"d.noBorrow({json.dumps(symbol)},{json.dumps(side)},{qty},{json.dumps(positions)},{json.dumps(equity)},{json.dumps(price)})")
    oil = [{"symbol": "CL=F", "qty": 1, "market_price": 71.4}]
    assert why("CL=F", "buy", 1, [], 71.4) is None
    assert why("MCL=F", "buy", 1, [], 100, 10000) is None  # exactly 100% is allowed
    assert "No borrowing" in why("CL=F", "buy", 1, [], 71.4, 10000)
    assert "No borrowing" in why("CL=F", "buy", 1, oil, 71.4)
    assert "No borrowing" in why("BZ=F", "buy", 1, oil, 74.0)  # counted across everything held
    assert "borrowing shares" in why("USO", "sell", 1, [], 73.0)
    assert why("CL=F", "sell", 1, oil, None, 5) is None  # getting out is always allowed
    assert "No borrowing" in why("CL=F", "sell", 3, oil, 71.4)
    assert "Waiting" in why("CL=F", "buy", 1, [], None)
