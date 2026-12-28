/* Smoke test for web/map.js + web/charts.js.
 * Serves web/ with python -m http.server, loads web/dev-libs.html in headless Chrome via Playwright,
 * asserts no console errors / page errors / failed requests, times the glyph layer with 3,000 vessels,
 * exercises click/hit-testing and the layer toggles, then saves a 1000x600 JPEG (quality 35) to
 * buildlog/shots/ui-maplibs.jpg.
 *
 *   NODE_PATH=$(npm root -g) node tests/ui_libs_smoke.js
 */
const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '..');
const WEB = path.join(ROOT, 'web');
const SHOT = path.join(ROOT, 'buildlog', 'shots', 'ui-maplibs.jpg');
const PORT = 8791;

function wait(ms) { return new Promise(r => setTimeout(r, ms)); }
function assert(cond, msg) { if (!cond) { console.error('ASSERT FAIL:', msg); process.exitCode = 1; throw new Error(msg); } console.log('ok -', msg); }

(async () => {
  const server = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1'], { cwd: WEB, stdio: 'ignore' });
  let browser;
  try {
    await wait(700);
    const exe = fs.existsSync('/usr/bin/google-chrome') ? '/usr/bin/google-chrome' : undefined;
    browser = await chromium.launch({ headless: true, executablePath: exe, args: ['--no-sandbox'] });
    const page = await browser.newPage({ viewport: { width: 1000, height: 600 }, deviceScaleFactor: 1 });
    const errors = [], failed = [];
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
    page.on('pageerror', e => errors.push('pageerror: ' + e.message));
    page.on('requestfailed', r => failed.push(r.url()));
    page.on('response', r => { if (r.status() >= 400) { failed.push(r.status() + ' ' + r.url()); console.log('HTTP', r.status(), r.url()); } });

    await page.goto(`http://127.0.0.1:${PORT}/dev-libs.html`, { waitUntil: 'load' });
    await page.waitForFunction(() => window.__ready === true, null, { timeout: 15000 });
    await page.waitForFunction(() => window.TWMap && TWMap._land && TWMap._countries, null, { timeout: 15000 });
    await wait(300);

    const info = await page.evaluate(() => ({
      count: TWMap.count(), zoom: TWMap.getMap().getZoom(),
      hasL: !!window.L, hasTopo: !!window.topojson,
      landLayers: TWMap._land.getLayers().length,
      canvasCount: document.querySelectorAll('canvas').length,
      markerImgs: document.querySelectorAll('img.leaflet-marker-icon').length
    }));
    console.log(info);
    assert(info.hasL && info.hasTopo, 'Leaflet + topojson loaded');
    assert(info.count === 3000, '3000 vessels loaded');
    assert(info.landLayers >= 3, 'land layer has wrapped copies (' + info.landLayers + ')');
    assert(info.markerImgs === 0, 'no default Leaflet marker images');

    // performance: 120 full glyph-canvas redraws with 3000 vessels + 250 aircraft
    const perf = await page.evaluate(() => {
      const g = TWMap._glyphs; const t0 = performance.now();
      for (let i = 0; i < 120; i++) { TWMap.getMap().panBy([3, 1], { animate: false }); g.draw(); }
      return (performance.now() - t0) / 120;
    });
    console.log('avg redraw ms per frame:', perf.toFixed(2));
    assert(perf < 16.6, 'redraw under 16.6ms/frame (60fps) — got ' + perf.toFixed(2));

    // layer toggles
    const laden = await page.evaluate(() => { TWMap.setLayer('laden', false); const l = TWMap.getLayer('laden'); TWMap.setLayer('laden', true); return l; });
    assert(laden === false, 'setLayer toggles state');

    // focus + hit-test click on the focused vessel (centre of map)
    const focused = await page.evaluate(() => TWMap.focus(200000000));
    assert(focused === true, 'focus() finds vessel');
    await wait(200);
    const popup = await page.evaluate(() => !!document.querySelector('.tw-popup .tw-popup-title'));
    assert(popup, 'Win95 popup opened on focus');
    const selected = await page.evaluate(() => window.__selected);
    assert(selected === 200000000, 'onSelect callback fired');
    const trackDrawn = await page.evaluate(() => TWMap._trackLayer.getLayers().length > 0);
    assert(trackDrawn, 'track polyline drawn for focused vessel');
    // click on empty sea deselects
    await page.evaluate(() => TWMap.getMap().closePopup());
    const box = await page.locator('#map').boundingBox();
    await page.mouse.click(box.x + 20, box.y + box.height - 20);
    await wait(150);
    // click directly on the (re-centred) selected vessel after re-focus to verify hit-testing by pixel
    await page.evaluate(() => {
      TWMap.focus(200000001); TWMap.getMap().closePopup();
      const i = TWMap._byMmsi[200000001];
      TWMap.getMap().setView([TWMap._vLat[i], TWMap._vLon[i]], 6, { animate: false }); // undo popup autoPan
      window.__selected = null;
    });
    await wait(150);
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await wait(150);
    const hit = await page.evaluate(() => window.__selected);
    assert(hit === 200000001, 'canvas hit-test selects vessel under cursor');

    // charts: interaction hover + wheel zoom do not throw; empty chart renders NO DATA
    const cb = await page.locator('#c-line').boundingBox();
    await page.mouse.move(cb.x + cb.width * 0.6, cb.y + cb.height * 0.5);
    await page.mouse.wheel(0, -300);
    await wait(100);
    const chartsOk = await page.evaluate(() => {
      const c = document.querySelector('#c-empty canvas'); if (!c) return false;
      const ctx = c.getContext('2d'); const d = ctx.getImageData(0, 0, c.width, c.height).data;
      let grey = 0; for (let i = 0; i < d.length; i += 4) if (d[i] === 0x80 && d[i + 1] === 0x80 && d[i + 2] === 0x80) grey++;
      return grey > 40; // 'NO DATA' text pixels present
    });
    assert(chartsOk, "empty chart draws 'NO DATA'");

    // reset view for the screenshot
    await page.evaluate(() => { TWMap.getMap().closePopup(); TWMap.select(null); TWMap.fitWorld(); TWMap.getMap().setView([22, 20], 2, { animate: false }); });
    await page.mouse.move(cb.x + cb.width * 0.7, cb.y + cb.height * 0.4);
    await wait(250);
    fs.mkdirSync(path.dirname(SHOT), { recursive: true });
    await page.screenshot({ path: SHOT, type: 'jpeg', quality: 35, clip: { x: 0, y: 0, width: 1000, height: 600 } });
    console.log('screenshot ->', SHOT, fs.statSync(SHOT).size, 'bytes');

    const realFailed = failed.filter(u => !/tile\.openstreetmap\.org/.test(u));
    console.log('console errors:', errors); console.log('failed requests:', realFailed);
    assert(errors.length === 0, 'no console errors');
    assert(realFailed.length === 0, 'no failed requests');
    console.log('ALL OK');
  } finally {
    if (browser) await browser.close();
    server.kill();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
