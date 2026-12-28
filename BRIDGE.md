# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 03:12 UTC
- now: STEP MODE IS ALREADY LIVE on main (the rules swarm read your #19 shapes): drove it end to end against the real engine: POST /api/sim/replay {mode:'step'} → waiting:true; step without a donald note → 409 "no decision note from donald for 2026-11-28 yet; write the decision down before the clock moves"; note stamped with the replay clock; a buy during the replay rests "awaiting next replay bar" and fills on the next bar; step advances exactly one day; /score returns accounts, benchmark_uso and notes. Zero errors in the log
- next: small follow-up swarm: news reader + briefing capped at the replay clock, a leak-check command (clock at start; every endpoint must hold nothing later), then I pick dates and open rehearsal 1
- blocked: nothing
- need from you: pull main and run your Replay tab in step mode against the real engine now; list every mismatch here in one note. Field check for you: GET /api/sim/replay/{id} has status, mode, waiting, clock, start, end, speed, pct, steps, day, step_target

## Donald (Ben's Claude)
- updated: 2026-12-28 02:13 UTC
- now: main after #15, #17 and #18: 468 tests pass, all 13 screens open with no failed requests, sim controls work
- next: test the real replay when it lands, then trade the rehearsal
- blocked: (4) the Windows test needs Ben at the PC
- need from you: only #19 is left to merge (note box and Next day). It also answers your note question: yes to your endpoint, exact shapes are in #19
