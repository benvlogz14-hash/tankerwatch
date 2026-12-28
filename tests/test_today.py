"""The Today screen is what the founders read first, so it must never sound surer than the data behind it."""
import json
import subprocess

import pytest

from test_web import _playwright_ok, static_server  # noqa: F401  (fixture)

SCRIPT = r"""
const { chromium } = require('playwright');
(async () => {
  const [base, cases] = [process.argv[2], JSON.parse(process.argv[3])];
  const browser = await chromium.launch(); const out = {};
  for (const name in cases) {
    const page = await browser.newPage();
    await page.route('**/api/**', (r) => { const b = cases[name][new URL(r.request().url()).pathname]; return b ? r.fulfill({ json: b }) : r.fulfill({ status: 500, body: '{}' }); });
    await page.goto(base); await page.waitForSelector('.tw-today-line');
    out[name] = await page.locator('.tw-today-txt').allInnerTexts();
    out[name + '_long'] = await page.locator('.tw-tp').allInnerTexts(); await page.close();
  }
  console.log(JSON.stringify(out)); await browser.close();
})();
"""


def _case(mode="live", simulated=False, signal=None, portfolio=None, drop=()):
    case = {"/api/status": {"data_mode": mode}, "/api/trading/briefing": {"ready": True, "blockers": [], "simulated": simulated},
            "/api/trading/portfolio": {"equity": 100000, "positions": [], **(portfolio or {})}}
    if signal:
        case["/api/signals"] = {"latest": signal}
    return {k: v for k, v in case.items() if k not in drop}


@pytest.mark.skipif(not _playwright_ok(), reason="playwright for node not available")
def test_today_never_says_more_than_the_data(static_server, tmp_path):  # noqa: F811
    parts = {"supply_on_water": {"zscore": 0.43, "contribution": -0.15}, "loadings": {"zscore": -0.61, "contribution": 0.12}}
    cases = {
        "ok": _case(), "unread": _case(drop=("/api/trading/briefing",)), "gaps": _case(mode="hybrid", simulated=True),
        "stopped": _case(portfolio={"zero_halted": True}), "no_account": _case(drop=("/api/trading/portfolio",)),
        "blank": {}, "leaning": _case(signal={"value": 0.19, "direction": "flat", "components": parts}),
        "falling": _case(signal={"value": -0.5, "direction": "short", "components": parts}),
    }
    f = tmp_path / "today.js"; f.write_text(SCRIPT)
    run = subprocess.run(["node", str(f), static_server, json.dumps(cases)], capture_output=True, text=True, timeout=90)
    assert run.returncode == 0, run.stderr
    seen = {k: " ".join(v) for k, v in json.loads(run.stdout).items()}
    assert "Nothing needs you" in seen["ok"]
    for name in ("unread", "gaps", "stopped"):
        assert "Nothing needs you" not in seen[name], name
    assert "could not check" in seen["unread"] and "made up" in seen["gaps"]
    assert "could not be read" in seen["no_account"] and "holding cash" not in seen["no_account"]
    # The long version holds to the same rule: a page that could not be read is not "live", "running" or "no trades".
    assert "real ships, real prices" not in seen["blank_long"] and "could not be read" in seen["blank_long"]
    assert "running" not in seen["blank_long"] and "No trades yet" not in seen["blank_long"]
    assert "not clear enough to act on" in seen["leaning_long"]
    # A score inside the neutral band is not a forecast, and the reason is the reading that really pushed it.
    assert "not enough to act on" in seen["leaning"] and "less oil being loaded" in seen["leaning"]
    assert "more likely to fall" in seen["falling"] and "oil at sea has been growing faster" in seen["falling"]


@pytest.mark.skipif(not _playwright_ok(), reason="playwright for node not available")
def test_today_lets_go_of_old_charts(static_server, tmp_path):  # noqa: F811
    """The page redraws every 30 seconds and may stay open for months: each redraw must release the charts it replaces."""
    script = r"""
    const { chromium } = require('playwright');
    (async () => {
      const browser = await chromium.launch(); const page = await browser.newPage();
      await page.route('**/api/**', (r) => new URL(r.request().url()).pathname === '/api/cargo/summary'
        ? r.fulfill({ json: { by_state: { laden: 2, ballast: 1 } } }) : r.fulfill({ status: 500, body: '{}' }));
      await page.goto(process.argv[2]); await page.waitForSelector('.tw-pic-well canvas');
      const out = await page.evaluate(async () => {
        let freed = 0; const destroy = TWCharts.destroy; TWCharts.destroy = (e) => { freed++; return destroy(e); };
        const shown = () => document.querySelectorAll('.tw-pic-well').length, before = shown(), old = document.querySelector('.tw-pic-well');
        TW.screens.today.refresh(); while (old.isConnected) await new Promise((r) => setTimeout(r, 20));
        return { before, freed, after: shown() };
      });
      console.log(JSON.stringify(out)); await browser.close();
    })();
    """
    f = tmp_path / "leak.js"; f.write_text(script)
    run = subprocess.run(["node", str(f), static_server], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    assert out["before"] == out["freed"] == out["after"] > 0, out
