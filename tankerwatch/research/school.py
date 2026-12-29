"""The school: one rule, four new markets, 400 tests at a time.

    python -m tankerwatch.research.school results/arena/school my_rule.py [more_rules.py ...]

Every run adds its tests to ``count.txt`` in the folder of the first rule, so the total is known. Rules are written as for the arena.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .arena import exam, load_rule


def main() -> None:
    data = {f.stem: pd.read_csv(f, index_col=0) for f in sorted(Path(sys.argv[1]).glob("*.csv"))}; rules = sys.argv[2:]
    if not data or not rules:
        raise SystemExit("usage: python -m tankerwatch.research.school FOLDER RULE.py ...")
    print(f"{'rule':28}{'market':8}wins hold  steady hold   fall in oil  luck")
    for f in rules:
        r = load_rule(f); es = {m: exam(r, d, start=1000, luck=200) for m, d in data.items()}
        for m, e in es.items():
            print(f"{Path(f).stem:28}{m:8}{e['in_profit']:4}{e['in_profit_holding']:5}{e['steadiness']:8.2f}{e['steadiness_holding']:5.2f}{e['worst_fall']:7.0%}{e['time_in_oil']:7.0%}{e['beats_luck']:6.0%}{'  PEEKS' if e['peeks'] else ''}")
        a = lambda k: float(np.mean([e[k] for e in es.values()]))  # noqa: E731
        print(f"{'':28}{'ALL':8}{a('in_profit'):4.0f}{a('in_profit_holding'):5.0f}{a('steadiness'):8.2f}{a('steadiness_holding'):5.2f}{max(e['worst_fall'] for e in es.values()):7.0%}{a('time_in_oil'):7.0%}{a('beats_luck'):6.0%}")
    c = Path(rules[0]).parent / "count.txt"; n = (int(c.read_text()) if c.exists() else 0) + 100 * len(data) * len(rules); c.write_text(str(n)); print("tests so far:", n)


if __name__ == "__main__":
    main()
