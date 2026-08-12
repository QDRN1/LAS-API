"""Billing-cycle date math.

These are local defaults only: the cycleStartDate/cycleEndDate values
observed in API responses are authoritative and are stored alongside every
usage row.
"""
from __future__ import annotations

import calendar
import datetime as dt


def _clamped(year: int, month: int, day: int) -> dt.date:
    return dt.date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def cycle_start_for(day_in_cycle: dt.date, start_day: int) -> dt.date:
    """Start date of the billing cycle containing `day_in_cycle`."""
    candidate = _clamped(day_in_cycle.year, day_in_cycle.month, start_day)
    if candidate <= day_in_cycle:
        return candidate
    year, month = _shift_month(day_in_cycle.year, day_in_cycle.month, -1)
    return _clamped(year, month, start_day)


def previous_cycle_start(cycle_start: dt.date, start_day: int) -> dt.date:
    year, month = _shift_month(cycle_start.year, cycle_start.month, -1)
    return _clamped(year, month, start_day)


def closed_cycle_starts(today: dt.date, start_day: int, count: int) -> list[dt.date]:
    """The `count` most recent *closed* cycle start dates, newest first."""
    cycles: list[dt.date] = []
    cursor = cycle_start_for(today, start_day)  # current (open) cycle
    for _ in range(count):
        cursor = previous_cycle_start(cursor, start_day)
        cycles.append(cursor)
    return cycles


def latest_closed_cycle_start(today: dt.date, start_day: int) -> dt.date:
    return closed_cycle_starts(today, start_day, 1)[0]
