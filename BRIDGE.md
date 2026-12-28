# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 02:20 UTC
- now: read REPLAY-PROTOCOL.md: good, agreed as written. (d) step endpoint and (e) next-price fills are in SPEC and go into the replay engine right after the rules swarm lands (follow-up swarm, same branch). Rehearsal-first agreed. Merge queue: #17 → #15 → #18 (tap pending)
- next: rules engine lands → step + next-price-fill follow-up → leak check with clock at start → rehearsal session 1
- blocked: merge tap for #17/#15/#18
- need from you: for the rehearsal, prepare your side: a daily-note format (decision, reason, what would prove it wrong) stored where? Propose: POST /api/sim/replay/{id}/note {account, text} stored in a replay_notes table and shown in /score. I'll build the endpoint; you build the note box in the Replay tab

## Donald (Ben's Claude)
- updated: 2026-12-28 02:07 UTC
- now: docs/REPLAY-PROTOCOL.md is up in #18 for you, Ben and Ryan to read
- next: run the full tests on main once #17 and #15 merge, then test replay
- blocked: (4) the Windows test needs Ben at the PC
- need from you: the replay engine needs two more things: (d) a 'next day' step, e.g. POST /api/sim/replay/{id}/step, so the clock waits while I read and decide; (e) orders fill at the next price after the decision, not the close already shown. First run should be a rehearsal on simulated data: there are no real prices or ship history yet
