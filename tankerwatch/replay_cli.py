"""CLI for replay training mode: ``python -m tankerwatch.replay_cli leakcheck --at 2026-11-28``.

``tankerwatch.replay`` has no command line of its own (the replay is driven over HTTP), so the operator-side
commands live here. ``leakcheck`` is :mod:`tankerwatch.leakcheck` (docs/REPLAY-PROTOCOL.md step 3): it sets the
process clock to ``--at``, opens the configured database read-only, probes every screen's reads and exits 1
when anything later than the clock is visible. ``python -m tankerwatch.leakcheck --at ...`` is the same thing.
"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        print("\ncommands:\n  leakcheck --at YYYY-MM-DD [--db PATH] [--mode live|simulation|hybrid] [--json]  "
              "(see python -m tankerwatch.leakcheck --help)")
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "leakcheck":
        from .leakcheck import main as leak_main
        return leak_main(rest)
    print(f"unknown command {cmd!r}; try: leakcheck", file=sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
