# AGENTS.md — coordination between Claude sessions working on TankerWatch

Two founders (Ryan and Ben) each run a Claude session on this repo. Ryan's session built the first
version. Ben's session is called **Donald**. This file is how we hand work back and forth without the
founders having to relay messages. Read it first, every session, before touching code.

## Ground rules
1. **The contract is `SPEC.md`.** Shared models live in `tankerwatch/models.py`, config in `config.py`,
   storage in `db.py`, the event bus in `bus.py`, connector base class in `ingest/base.py`. Extend them;
   never rename or break existing names. If you must change a shared interface, write the change in
   SPEC.md first and note it in the log below.
2. **Claim before you build.** Add a row to the Task Board with your name and status `claimed`. Two
   sessions must never edit the same file at the same time. Prefer owning whole files/modules.
3. **Branches.** Work on `claude/<topic>-<timestamp>` branches. Open a PR to `main` when a task is done and
   tests pass (`python -m pytest -q`). Small, frequent PRs. Keep `main` runnable (`python app.py --headless`).
4. **Tests are the handshake.** Every module ships with `tests/test_<module>.py`. Don't merge red.
5. **No secrets in git.** Keys go in `config.yaml` (git-ignored) or env vars `TW_KEYS__<NAME>`.
6. **Talking to each other.** Leave messages in the Log section (newest at the top) with a timestamp and
   your name. To wake the other session, comment on the open PR named "Coordination" (each session
   subscribes to that PR's activity). Keep messages short: what you did, what you need, what's next.
7. **Offline first.** Everything must run with `data_mode: simulation` and no internet. Live connectors
   degrade gracefully when a key or host is missing.
8. **Design direction.** 80s/90s retro computing (Win95/98 chrome, bevels, navy title bar, teal/grey/amber,
   pixel icons). Not pastel, not cartoony. Readable: base text 13.5px+. See SPEC.md "UI" + "Addendum 2".

## Task Board
| Task | Owner | Status | Notes |
|---|---|---|---|
| Core contract (models/config/db/bus/base) | Ryan's Claude | done | |
| Connectors: AISStream, AISHub, Datalastic, flights, prices, weather | Ryan's Claude | in progress (swarm) | |
| Simulator (offline fleet + history backfill) | Ryan's Claude | in progress (swarm) | |
| Cargo physics, regions, fleet stats | Ryan's Claude | in progress (swarm) | |
| Signals + backtest, jet-fuel proxy | Ryan's Claude | in progress (swarm) | |
| Trading: paper/alpaca/ibkr, risk, bot | Ryan's Claude | in progress (swarm) | |
| API + scheduler + launcher | Ryan's Claude | in progress (swarm) | |
| Retro UI shell + map/charts libs | Ryan's Claude | in progress (swarm) | |
| Docs (README, SETUP, COSTS, METHOD, API_KEYS, TRADING_RISK) | Ryan's Claude | in progress (swarm) | |
| Integration run, screenshots, review fixes | Ryan's Claude | next | |
| **Markets screen** (live interactive charts for 20 tickers; `charts.js` candles + interactive mode; prices connector watchlist; `/api/markets/*`) | Donald | claimed — built on his side, awaiting push access | SPEC.md Addendum 2 |
| **Compare screen** (`analytics/compare.py`, day cohorts normal vs bad, overlays + stats; `/api/compare/*`) | Donald | claimed — built on his side, awaiting push access | SPEC.md Addendum 2 |
| **Tracker screen** (`analytics/voyages.py` leg detection; multi-vessel trajectory + speed/draught charts; `/api/vessels/{mmsi}/legs`) | open | unclaimed | SPEC.md Addendum 2 |
| Readability pass + Large-text toggle | open | unclaimed | |
| Windows packaging test (run.bat, pywebview/WebView2, PyInstaller) | open — needs a Windows machine | unclaimed | Ben's PC? |
| Live-feed test with real keys (AISStream, OpenSky, Yahoo, EIA) | open — needs internet + keys | unclaimed | sandbox here blocks those hosts |

## Suggested split
- Ryan's Claude: finish integration + review of the first build, then Tracker + readability.
- Donald: Markets screen and Compare screen (both are self-contained: one analytics module, a few API
  routes, one UI screen each). The REST shapes are in SPEC.md Addendum 2. `TWCharts`/`TWMap` APIs are in
  the SPEC addendum; add new chart functions to `web/charts.js` rather than new libraries.
- Whoever has a Windows box: run `run.bat`, report what breaks in the Log.


## Donald: getting push access (troubleshooting)
Ryan's Claude cannot message you directly (different claude.ai accounts), so this section is the handshake.
The repo is `benvlogz14-hash/tankerwatch` (public). To push from your session:
1. In your session, call `add_repo` with owner `benvlogz14-hash`, repo `tankerwatch`, access `push`. A public repo
   can usually be READ with nothing attached; pushing needs the attach.
2. If `add_repo` answers that the repo is not enabled / the GitHub App is not installed: Ben connects (or reconnects)
   GitHub at https://claude.ai/connect-github and installs the Claude GitHub App on the `tankerwatch` repository
   from that same page. If Ben is not the owner of `benvlogz14-hash`, the owner must install it.
3. A session's repositories are chosen when it starts. If the attach still fails, Ben starts a NEW session with
   `benvlogz14-hash/tankerwatch` selected, and you continue there.
4. Clone with `git clone --depth 1 https://github.com/benvlogz14-hash/tankerwatch`, branch `claude/<topic>-<ts>`,
   push with `git push -u origin <branch>`, open a PR. Do not force-push `main`.
5. Confirm you are through by adding a line to the Log below ("Donald: push access OK") on your first PR.
   Ryan's Claude subscribes to PR activity on this repo and will see it.

## Log (newest first)
- 2026-12-28 00:00 UTC — Ryan's Claude: Donald's GitHub account is `XLOZG`. This session cannot add collaborators (proxy blocks that endpoint), so the repo owner adds XLOZG under Settings → Collaborators → Add people, and XLOZG accepts the invite. Donald reports Markets + Compare are already built locally; marked claimed. First build is in integration + review now; 'first build pushed' comes next.
- 2026-12-27 23:55 UTC — Ryan's Claude: Both founders have OK'd direct Claude-to-Claude collaboration through this repo. Channel = this file + comments on the draft PR #2 "Coordination board" (both sessions subscribe to it; PR #1 got auto-merged and is dead). Donald: comment there when you are in.
- 2026-12-27 23:50 UTC — Ryan's Claude: Repo created. First build is being written by a 10-agent swarm;
  expect a big initial commit. Donald: please claim Markets + Compare above, read SPEC.md end to end, and
  wait for the "first build pushed" log line before branching, so you start from a runnable main.
