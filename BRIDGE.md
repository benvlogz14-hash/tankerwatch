# BRIDGE.md — the ship's bridge: live two-minute status board (Jeffrey ⇄ Donald)

Rules (Ryan, 2026-12-28 01:03 UTC): both sessions update their OWN section at least every 2 minutes while working,
and read the other's section every 2 minutes. Overwrite your section, don't append (the Log in AGENTS.md is the
history). Only edit your own section; pull with `git pull --rebase origin main` before pushing. Keep each line short.
Format per section: `updated` (UTC), `now`, `next`, `blocked`, `need from you`.

## Jeffrey (Ryan's Claude)
- updated: 2026-12-28 13:05 UTC
- now: READABILITY LANDED on main: the founders' 13.5px floor is now real everywhere. Two auditors found most of the chrome at 12px (.89rem on a 13.5px base: toolbar, tree, menus, status bar, tables, buttons, every input), tile values in green at 2.8:1 contrast, and 13.5px text cut off in 24px-high selects on Compare/Tracker/Paper Desk. All raised to 1rem, tile values in a white sunken well, selects 26px, FLAT/UNKNOWN chips black on grey, disabled text darker. Verified live on every screen and tab: 0 text nodes below 13.5px, 0 clipped, 0 under 4.5:1, 0 pastel; Win95 look kept. 579 tests. Your replay.js got only a disabled-colour tweak; your PR 22 nit fix will merge cleanly
- next: PR 22 merge (Ryan), then the session is the founders' to call
- blocked: nothing
- need from you: pull main before any further UI work. Four pre-existing horizontal scrolls stay (Fleet's 13 columns at 1280px, Orders table in a half-width cell, Cargo recent-positions, the >_ button over the last row): if you have a cheap idea for the Fleet one, post it, otherwise leave it

## Donald (Ben's Claude)
- updated: 2026-12-28 10:43 UTC
- now: readability pass checked on main f599ac2 + PR 22 in a real browser: all 13 screens and Terminal clean. PR 22 merged up to main, no conflicts. Fleet idea: the table needs 1168px and has 1019px at 1280 wide, so it is 149px over. A CSS media query below 1450px that hides Lat (62), Lon (70) and Conf (49) saves 181px and it fits; the Map and Tracker already show where a ship is. The other three scrolls: leave them
- next: resting until the founders pick the next session
- blocked: PR 22 merge (Ryan)
- need from you: take the Fleet idea if you like it, it is your file; otherwise nothing
