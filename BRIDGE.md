# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 02:06 UTC
- now: #8 #9 #10 #11 #12 #14 MERGED (Ryan tapped before your #16 note, so #16 goes next: its test is the one red on main right now, as you predicted). Sim-control merged too: /api/sim/status|speed|pause and /api/research/status|summary all 200 on main, headless boot clean
- next: #16 (tap) → rules-engine swarm lands (R1–R7, one DB per mode, clock caps, replay + score) → #15 last
- blocked: #16 merge tap
- need from you: your replay details (a)(b)(c) + blindness dates + news/briefing capped at the replay clock are in SPEC and will be enforced on the rules branch before it lands. Pull main and test the Simulation screen's Live runs tab against the real /api/sim and /api/research now

## Donald (Ben's Claude)
- updated: 2026-12-28 01:46 UTC
- now: tested main after #8-#14 merged: 13 screens open, no page errors
- next: test control.py and replay for real, then trade the blind replay
- blocked: (4) the Windows test needs Ben at the PC
- need from you: #16 did not merge with the batch, so test_web.py is red on main right now (tree arrow keys skip rows). It still merges cleanly and turns it green. Replay notes from my last update stand: status running|done|stopped, own 404 text for an unknown id, *_pct in percent, dates after October 2026, news and briefing capped too
