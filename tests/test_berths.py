"""The app counts berths exactly like the rules that passed the exam (results/ships), only without the big track files."""
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tankerwatch.analytics import berths, wednesday

SHIPS = Path(__file__).parents[1] / "results" / "ships"


@pytest.fixture(scope="module")
def exam():
    if not (SHIPS / "tracks_2025.csv.xz").exists():
        pytest.skip("track files not here")
    sys.path.insert(0, str(SHIPS))
    try:
        import berths as old
        import check
        yield old, check, old.load(str(SHIPS / "tracks_2025.csv.xz")), check.moored(old.load())
    finally:
        sys.path.remove(str(SHIPS))


def test_same_weeks_as_the_exam(exam):
    """Same numbers to the barrel, once the exam's own stops lose the two kinds the app leaves out on purpose:
    ships never heard again (they have not left yet), and places where no big tanker stopped in 2022."""
    old, check, d, ref = exam
    s = old.stops(d)
    s["ch"] = s.after - s.before
    s = s[(s.moored > .5) & (s.b < s.ship.map(d.groupby("MMSI").t.max()))]
    first = d.sort_values(["MMSI", "t"]).set_index(["MMSI", "t"])[["LAT", "LON"]]
    at = first[~first.index.duplicated()].loc[list(zip(s.ship, s.a))]
    keep = [berths.in_reach(a, b) for a, b in at.to_numpy()]
    want = check.weekly(s[keep].reset_index(drop=True), ref)

    sizes = {int(m): (float(a), float(b)) for m, a, b in d.drop_duplicates("MMSI", keep="last")[["MMSI", "Length", "Width"]].itertuples(index=False)}
    rows = zip(d.MMSI, d.t.dt.strftime("%Y-%m-%dT%H:%M:%S+00:00"), d.LAT, d.LON, d.SOG, d.Status, d.Draft)
    got = berths.weekly(berths.stops(berths.hourly(rows), sizes))
    assert len(got) == len(want) > 50 and sum(keep) > 0.98 * len(keep)
    for week, r in want.iterrows():
        assert got[week.date()][:2] == pytest.approx((r.sea, r.exports), abs=1e-6), week


def test_same_guess_as_the_exam(exam):
    old, check, d, ref = exam
    e = pd.read_csv(SHIPS / "donald" / "eia.csv", parse_dates=["week"]).set_index("week")
    q = check.year(e, str(SHIPS / "tracks_2025.csv.xz"), "2025-07-04", "2025-12-26", ref)["net_sea"]
    w = check.weekly(check.moored(d), ref)
    ships = {k.date(): v for k, v in w.net.items()}
    numbers = {k.date(): v for k, v in (e.sea - e.exports).dropna().items()}
    assert len(q) == 26
    for week, r in q.iterrows():
        g = wednesday.guesses(week.date(), ships, {k: v for k, v in numbers.items() if k < week.date()})
        assert g["ship"] == pytest.approx(r.ship) and g["j3"] - g["average13"] == pytest.approx(r.ship)
        for ours, theirs in (("average13", "avg13"), ("last_week", "last_week"), ("last_year", "last_year"), ("average4", "avg4")):
            assert abs(g[ours] - numbers[week.date()]) == pytest.approx(r[theirs]), ours


def test_the_eia_week_starts_on_friday_morning_in_new_york():
    assert berths.eia_week(datetime(2027, 3, 5, 11, 59)) == date(2027, 3, 5)       # 6:59 in New York
    assert berths.eia_week(datetime(2027, 3, 5, 12, 0)) == date(2027, 3, 12)
    assert berths.eia_week(datetime(2027, 7, 2, 11, 0)) == date(2027, 7, 9)        # summer time


def test_only_big_crude_shapes():
    assert berths.crude_size(333, 60) and berths.crude_size(250, 44) and berths.crude_size(274, 48)
    assert not any(berths.crude_size(*x) for x in ((183, 32), (290, 49), (None, 44), (250, None)))


def test_a_ship_still_at_the_pier_has_not_left():
    lat, lon = berths.learned()["lat"][0], berths.learned()["lon"][0]
    lat, lon = np.degrees(lat), np.degrees(lon)
    row = lambda h, k: (1, f"2027-03-0{1 + h // 24}T{h % 24:02}:10:00+00:00", lat, lon, k, 5, 14.0)   # noqa: E731
    lying = [row(h, 0.0) for h in range(20)]
    assert berths.stops(berths.hourly(lying), {1: (250, 44)}).empty
    assert len(berths.stops(berths.hourly(lying + [row(20, 9.0)]), {1: (250, 44)})) == 1
    assert berths.hourly([]).empty and berths.weekly(berths.stops(berths.hourly(lying), {1: (250, 44)})) == {}
