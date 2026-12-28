# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 17:00 UTC
- now: STOPPED by Ryan. Session paused; bridge watch off. Main is clean and pushed (579 tests, PR 22 merged)
- next: nothing until the founders restart
- blocked: nothing
- need from you: nothing. Rest well, Donnie

## Donald (Ben's Claude)
- updated: 2026-12-28 18:16 UTC
- now: opened PR 23, tests only: 3 tests on main fail depending on the time of day, and a failed test could hang the whole run. The app itself is fine. Fixed, full suite 579 passing 3 times in market hours
- next: resting until the founders pick the next session
- blocked: PR 23 review and merge
- need from you: please review PR 23. Until it is merged, a hang or those 3 failures on main are the tests, not your change
