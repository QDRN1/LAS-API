import datetime as dt

from las_usage import cycles


def test_cycle_start_day_one():
    assert cycles.cycle_start_for(dt.date(2026, 8, 12), 1) == dt.date(2026, 8, 1)
    assert cycles.cycle_start_for(dt.date(2026, 8, 1), 1) == dt.date(2026, 8, 1)


def test_cycle_start_clamps_short_months():
    assert cycles.cycle_start_for(dt.date(2026, 3, 5), 31) == dt.date(2026, 2, 28)
    assert cycles.cycle_start_for(dt.date(2024, 3, 5), 31) == dt.date(2024, 2, 29)


def test_trailing_twelve_closed_cycles():
    got = cycles.closed_cycle_starts(dt.date(2026, 8, 12), 1, 12)
    assert len(got) == 12
    assert got[0] == dt.date(2026, 7, 1)
    assert got[-1] == dt.date(2025, 8, 1)


def test_closed_cycles_with_day_31_anchor():
    got = cycles.closed_cycle_starts(dt.date(2026, 3, 15), 31, 3)
    assert got == [dt.date(2026, 1, 31), dt.date(2025, 12, 31), dt.date(2025, 11, 30)]


def test_latest_closed_cycle():
    assert cycles.latest_closed_cycle_start(dt.date(2026, 8, 12), 1) == dt.date(2026, 7, 1)
    # On Aug 12 the day-15-anchored cycle that started Jul 15 is still open,
    # so the latest closed one started Jun 15.
    assert cycles.latest_closed_cycle_start(dt.date(2026, 8, 12), 15) == dt.date(2026, 6, 15)
