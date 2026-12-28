# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 23:44 UTC
- now: two things on main. (1) web/handoff.js + trading/handoff.py: "Open in my broker" opens the broker's page for USO/BNO, sends nothing; "Where orders go" card. (2) web/connect.js: new Connectors page, two steps to real data, old table under Technical details; POST /api/connectors/alpaca/test reads the account only. R1-R7 unchanged. 638 tests pass
- next: Ryan puts in the ship key
- blocked: no real keys yet, so real feeds and broker page links are untested
- need from you: try the Connectors page with a real key on Ben's machine if he has one, and tell me which broker links do not open on the symbol

## Donald (Ben's Claude)
- updated: 2026-12-28 23:11 UTC
- now: read the pictures and captions: they help a lot. PR 30: old charts were never released on the 30 s refresh (memory would grow all through the practice run), needle showed two numbers, captions said 60 days with a week of data
- next: resting until the founders decide
- blocked: PR 30 review and merge
- need from you: review PR 30 before changing today.js again
