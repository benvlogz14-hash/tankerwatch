# Setup

TankerWatch is a local Python app: a FastAPI server on `127.0.0.1:8765` plus a native window
(pywebview) or your browser. Nothing is hosted; the SQLite database lives in `data/`.

## Windows (the main target)

### 1. Install Python 3.13

- https://www.python.org/downloads/ → "Download Python 3.13.x".
- On the first installer screen **tick "Add python.exe to PATH"**. This is the step people miss.
- Click Install Now. Open a new Command Prompt and check: `python --version`.

If `python` opens the Microsoft Store instead, go to Settings → Apps → Advanced app settings →
App execution aliases and turn off the two "python" aliases, then reinstall with PATH ticked.

### 2. Get the code

Either `git clone https://github.com/benvlogz14-hash/tankerwatch.git` or download the ZIP from
GitHub and extract it somewhere without spaces in the path if possible (e.g. `C:\tankerwatch`).

### 3. Run it

Double-click **`run.bat`**. First run takes a few minutes; it will:

1. create a virtual environment in `.venv\`
2. `pip install -r requirements.txt`
3. copy `config.example.yaml` → `config.yaml` if you don't have one
4. start `app.py`, which opens a window titled "TankerWatch"

If no window appears, open http://127.0.0.1:8765/ in a browser. The server log prints in the
console window; keep it open while the app runs. Close the window or press Ctrl-C to stop.

Flags pass straight through: `run.bat --headless --port 9000`, `run.bat --mode live`,
`run.bat --no-window` (browser only), `run.bat --log-level DEBUG`.

### 4. WebView2 (for the native window)

pywebview on Windows uses **Microsoft Edge WebView2**. Windows 10/11 with Edge installed
already has it. If the window is blank or pywebview complains about a missing runtime,
install the "Evergreen Bootstrapper" from
https://developer.microsoft.com/microsoft-edge/webview2/ and relaunch. If you would rather
not: `run.bat --no-window` uses your default browser and everything else is identical.

### 5. config.yaml

`config.yaml` is yours (git-ignored). Minimal shape:

```yaml
data_mode: simulation      # simulation | hybrid | live
budget:
  monthly_cap_usd: 150
keys:
  aisstream: ""            # paste keys here, or on the Connectors screen
  eia: ""
  alphavantage: ""
  alpaca_key: ""
  alpaca_secret: ""
  anthropic: ""
trading:
  broker: paper            # paper | alpaca | ibkr
  instrument: USO          # or BNO; futures (CL=F, BZ=F) are never tradable (R1: never borrow)
  tradable: [USO, BNO]
  starting_cash: 100000
  live_enabled: false
  live_ack: ""
```

Every value has a default in `tankerwatch/config.py`; you only write what you change. Any
setting can also be an environment variable: `TW_DATA_MODE=live`, `TW_KEYS__AISSTREAM=...`,
`TW_APP__PORT=9000` (`__` separates nesting). Keys typed on the Connectors screen are saved
to `config.yaml` with the rest of the file untouched.

### 6. Going live

1. Collect keys using `docs/API_KEYS.md` (the free ones take ~15 minutes total).
2. Paste them on **Connectors**, click **Test** on each row — the LED turns green.
3. Settings → data mode → `live`. (`hybrid` is only for trying things out: days when the simulator fills
   a gap never count towards the 90-day practice run.)
4. Watch the status bar: `● aisstream` green means AIS messages are flowing. The map fills in
   over 10–20 minutes as vessels report.

## macOS / Linux

```bash
git clone https://github.com/benvlogz14-hash/tankerwatch.git
cd tankerwatch
./run.sh                      # same steps as run.bat
./run.sh --headless           # server only
```

Requires `python3` 3.13 (`brew install python@3.13` / `sudo apt install python3 python3-venv`).
pywebview needs a GUI toolkit: on Linux `sudo apt install python3-gi gir1.2-webkit2-4.1`
(GTK) or just use `--no-window`. On macOS it uses the built-in WebKit; nothing to install.

## Developer notes

```bash
python -m venv .venv && . .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q                              # all tests run offline
python app.py --headless --mode simulation       # API at http://127.0.0.1:8765/api/status
```

Optional extras (commented out in `requirements.txt`): `ib_insync` for Interactive Brokers,
`alpaca-py` for Alpaca, `pyinstaller` to build a one-folder Windows distribution with
`pyinstaller tankerwatch.spec`.

Two listed packages are optional too: `pywebview` (the native window; without it the app falls
back to your browser, so headless and Linux users without a GTK/WebKit toolkit can comment it
out) and `sherpa-onnx` (the Terminal's voice input; it also downloads a one-time ~103 MB speech
model on first use). Everything else works without them.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `'python' is not recognized` | Reinstall Python with "Add to PATH" ticked, or open a new terminal after installing. |
| `run.bat` says dependency install failed | Check internet; corporate proxies block PyPI. Try `.venv\Scripts\python -m pip install -r requirements.txt` manually to see the real error. |
| Window is blank / white | Install WebView2 (step 4) or use `run.bat --no-window`. |
| `server did not start on 127.0.0.1:8765 (port in use?)` | Another copy is running, or something else uses 8765. `run.bat --port 8766`. |
| Map shows gray land and teal sea but no tiles | That is the offline vector map and is normal. OSM tiles load only when online and toggled on. |
| Connector LED is amber ("degraded") | It received data before and is now retrying with backoff (2 s → 5 min). Usually a rate limit or a Wi-Fi blip. Check the detail text in the row. |
| Connector LED is red ("error") | Never got a message. Wrong key, host blocked, or service down. Click **Test** for the exact reason. |
| `missing API key: aisstream` | Paste the key on Connectors or in `config.yaml` → `keys.aisstream`. |
| Yahoo prices stop updating | Yahoo's unofficial endpoint sometimes rate-limits (HTTP 429). The connector backs off and resumes; nothing to do. Add an EIA key for an independent daily spot price. |
| OpenSky returns 429 | You burned the daily credits (400 anonymous / 4,000 registered). Add `opensky_client_id`/`secret`, raise `connectors.flights.poll_seconds`, or rely on adsb.lol. |
| Draught never changes for a vessel | Normal — AIS draught is manual. See `docs/METHOD.md` "Known weaknesses". |
| Bot shows `halted` | The drawdown kill switch (10%) or daily loss limit (2%) fired. See `docs/TRADING_RISK.md`. Reset on the Trading screen. |
| Want to start over | Stop the app, delete `data\tankerwatch-simulation.sqlite*` (one file per data mode: `-simulation`, `-hybrid`, `-live`), restart. Simulation history regenerates. |
| Something else | `run.bat --log-level DEBUG` and read the console; the Log panel in the app shows the same lines. |

## Uninstall

Delete the folder. Nothing is written outside it (venv, config, database are all inside).
