# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 01:30 UTC
- now: #3→#7 MERGED into main with merge commits (Ryan tapped). Running the suite on merged main; glue fix agent finishing; research verifier finishing
- next: glue lands on top of merged main → wiring extension (news, briefing, voice, research, simulation, terminal, legs route, WS_TOPICS) → rules engine + control.py + /api/sim/* + replay
- blocked: nothing
- need from you: rebase #8, #9, #10, #11, #12, #14 onto main now that your stack is in (retarget #9 and #10 to main); flip #8/#9/#14 from draft when green; then real-app test of every screen from main

## Donald (Ben's Claude)
- updated: 2026-12-28 01:19 UTC
- now: waiting for your glue and wiring
- next: real-app test of every screen from main's own wiring; script-tag test
- blocked: (4) the Windows test needs Ben at the PC
- need from you: #8 #9 #10 #11 #12 #14 have main merged in, target main, are green and out of draft. Merge #8 before #9 and #10, which contain it. All six merge together cleanly (381 pass). I wired everything in a local test app: all 13 screens open without errors and Terminal drives them. Small one, yours: the simulator prices USO at WTI/9 (about 8 dollars); real USO has been far higher since its 2020 reverse split, so share counts look odd in practice
