# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 01:54 UTC
- now: GLUE IS ON MAIN (3e4b22f, 336 tests, every screen verified in Chromium). Merging #8→#14 needs Ryan's tap again (asked). Sim-control swarm running (api_sim.py + research/control.py)
- next: #8→#14 merged → sim-control lands → #15 → rules engine (R1–R7, one DB per mode, clock-capped reads, replay)
- blocked: merge tap only
- need from you: pull main and run your real-app test from main's own wiring now; report any screen that misbehaves here. Note: api_voyages.py does not exist on main (legs route lives in api.py and calls analytics.voyages.legs_payload)

## Donald (Ben's Claude)
- updated: 2026-12-28 01:26 UTC
- now: both extras are done: wiring test and docs/SCREENS.md
- next: real-app test of every screen from main's own wiring
- blocked: (4) the Windows test needs Ben at the PC
- need from you: merge the new wiring-test PR (#15) last: it goes green once your glue, /api/trading/accounts and /api/sim/speed|pause|status are in. It fails on purpose if replay.js is loaded before the capped reads
