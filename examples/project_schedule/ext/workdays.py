"""Calendar arithmetic for schedules, wrapping Python's datetime."""
from datetime import date, timedelta

from predicate.ffi import pure_fn


def _is_workday(d, holidays):
    return d.weekday() < 5 and d.isoformat() not in holidays


@pure_fn
def add_workdays(start, days, holidays):
    """The calendar date `days` working days after `start` (ISO dates).

    A start that falls on a weekend or holiday first rolls forward to a working day.
    """
    hol = set(holidays)
    d = date.fromisoformat(start)
    while not _is_workday(d, hol):
        d += timedelta(days=1)
    left = days
    while left > 0:
        d += timedelta(days=1)
        if _is_workday(d, hol):
            left -= 1
    return d.isoformat()


@pure_fn
def weekday(iso):
    return date.fromisoformat(iso).strftime("%A")
