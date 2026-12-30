"""What Donald found in the Race, now fixed:  python results/arena/vetting/race_check.py   (from the repository root)"""
import sys

sys.path[:0] = [".", "tests"]
from datetime import datetime, timedelta, timezone

from test_race import _at, _prices, _run

from tankerwatch.trading import race

passed = lambda j, q: [x["passed"] for x in race.standings(j, q)["pots"][1:]]  # noqa: E731
for seed in range(1, 60):                                     # 1. the first made-up market in which a rule passes
    p = _prices(seed=seed); j = _run(p, 1020, 1090); holed = {f: s.drop(s.index[1040]) for f, s in p.items()}; early = race.judge(j, holed); race.judge(j, p)
    if any(passed(j, p)):
        print("1. judged with a price missing:", early, "| verdict with prices", passed(j, p), "| offline or just restarted", passed(j, None), "| one old price missing", passed(j, holed))
        break
p = _prices(); days = p["USO"].index; j = _run(p, 1020, 1050)  # 2. BNO's price for one day arrives a day late
race.record(j, {"USO": p["USO"].iloc[:1052], "BNO": p["BNO"].iloc[:1052].drop(days[1050])}, _at(days[1051]))
race.record(j, {f: s.iloc[:1052] for f, s in p.items()}, _at(days[1051]))
print("2. lost day in the journal:", days[1050].isoformat() in j["days"], "| screen says all good:", race.standings(j, p)["health"]["ok"])
j = _run(p, 1020, 1030); d = days[1030]                        # 3. a Monday written down on Friday
race.record(j, {f: s.iloc[:1031] for f, s in p.items()}, datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc) + timedelta(days=4))
print("3. a", d.strftime("%A"), "saved 4 days later is marked late:", j["days"][d.isoformat()]["late"])
