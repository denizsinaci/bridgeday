"""Workdays, public holidays and the leave-cost calculation.

The rules (see the README for the user-facing version):

* Free days are weekends (anything not in ``workdays``), public holidays for
  the configured country/subdivision, and personal ``extra_days_off``.
* Every workday strictly between the outbound departure date ``D1`` and the
  return arrival date ``D2`` costs one leave day.
* ``D1``, if a workday, is free when the outbound departs at or after
  ``depart_after`` (local time); otherwise it costs a day.
* ``D2``, if a workday, is free when the return lands at or before
  ``arrive_before`` (local time); otherwise it costs a day.
* A trip must last at least one night (``D1 != D2``) and must contain at least
  one free day in ``[D1, D2]``.

All times are local wall-clock times as printed on the ticket, so daylight
saving changes need no special handling: only dates and clock readings are
compared, never durations.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from bridgeday.models import FreeDay, LeaveBreakdown, LeaveDay

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
WEEKDAY_ABBR = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_WORKDAYS = frozenset(range(5))  # Mon..Fri


def date_range(start: date, end: date) -> list[date]:
    """Inclusive list of dates from ``start`` to ``end``."""
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def load_public_holidays(
    country: str | None, subdivision: str | None, years: Iterable[int]
) -> dict[date, str]:
    """Public holidays from the ``holidays`` package, keyed by date.

    Raises ``ValueError`` with a readable message for unknown codes.
    """
    if not country:
        return {}
    import holidays as holidays_lib

    code = country.upper()
    supported = holidays_lib.list_supported_countries()
    if code not in supported:
        raise ValueError(f"No public-holiday data for country {country!r}")
    subdiv = subdivision.upper() if subdivision else None
    if subdiv is not None and subdiv not in supported[code]:
        valid = ", ".join(supported[code]) or "none"
        raise ValueError(f"Unknown subdivision {subdivision!r} for {code} (valid: {valid})")
    try:
        calendar = holidays_lib.country_holidays(
            code, subdiv=subdiv, years=list(years), language="en_US"
        )
    except Exception:
        # Some calendars have no English names; fall back to the local language.
        calendar = holidays_lib.country_holidays(code, subdiv=subdiv, years=list(years))
    return {d: str(name) for d, name in sorted(calendar.items())}


@dataclass(frozen=True)
class LeaveRules:
    """Everything needed to price a trip in leave days."""

    workdays: frozenset[int] = DEFAULT_WORKDAYS
    holidays: dict[date, str] = field(default_factory=dict)
    extra_days_off: frozenset[date] = frozenset()
    depart_after: time = time(17, 30)
    arrive_before: time = time(8, 30)

    def free_reason(self, day: date) -> str | None:
        """Why ``day`` is free, or ``None`` if it is a normal workday."""
        if day in self.holidays:
            return f"holiday: {self.holidays[day]}"
        if day.weekday() not in self.workdays:
            return WEEKDAY_NAMES[day.weekday()]
        if day in self.extra_days_off:
            return "personal day off"
        return None

    def is_free(self, day: date) -> bool:
        return self.free_reason(day) is not None

    def is_workday(self, day: date) -> bool:
        return not self.is_free(day)

    # -- exact cost --------------------------------------------------------

    def leave_cost(self, departure: datetime, arrival: datetime) -> LeaveBreakdown:
        """Exact leave cost of leaving at ``departure`` and getting home at ``arrival``.

        ``departure`` is the outbound departure (local time at the home
        airport); ``arrival`` the return arrival (local time at the home
        airport).
        """
        d1, d2 = departure.date(), arrival.date()
        if d2 <= d1:
            raise ValueError("a trip must last at least one night (return date after departure)")
        leave: list[LeaveDay] = []
        free: list[FreeDay] = []
        for day in date_range(d1, d2):
            reason = self.free_reason(day)
            if reason is not None:
                free.append(FreeDay(day, reason))
                continue
            if day == d1:
                if departure.time() < self.depart_after:
                    leave.append(
                        LeaveDay(
                            day,
                            f"outbound departs {departure:%H:%M}, before {self.depart_after:%H:%M}",
                        )
                    )
            elif day == d2:
                if arrival.time() > self.arrive_before:
                    leave.append(
                        LeaveDay(
                            day, f"return lands {arrival:%H:%M}, after {self.arrive_before:%H:%M}"
                        )
                    )
            else:
                leave.append(LeaveDay(day, "workday away"))
        return LeaveBreakdown(start=d1, end=d2, leave_days=tuple(leave), free_days=tuple(free))

    # -- date-only bounds (used before flight times are known) --------------

    def optimistic_leave(self, d1: date, d2: date) -> int:
        """Lower bound on leave for a trip from ``d1`` to ``d2``.

        Assumes the boundary days can be free (evening departure, early
        arrival), so only workdays strictly inside the trip count.
        """
        return sum(
            1
            for day in date_range(d1 + timedelta(days=1), d2 - timedelta(days=1))
            if self.is_workday(day)
        )

    def pessimistic_leave(self, d1: date, d2: date) -> int:
        """Upper bound: every workday from ``d1`` to ``d2`` inclusive costs a day."""
        return sum(1 for day in date_range(d1, d2) if self.is_workday(day))

    def has_free_day(self, d1: date, d2: date) -> bool:
        return any(self.is_free(day) for day in date_range(d1, d2))

    def trip_dates_possible(self, d1: date, d2: date, budget: int) -> bool:
        """Can some flight times make ``d1``..``d2`` a valid trip within ``budget``?"""
        return d2 > d1 and self.has_free_day(d1, d2) and self.optimistic_leave(d1, d2) <= budget


def feasible_dates(
    rules: LeaveRules,
    start: date,
    end: date,
    budget: int,
    min_nights: int,
    max_nights: int,
) -> tuple[list[date], list[date]]:
    """Outbound and return dates that can be part of at least one valid trip.

    Outbound dates lie in ``[start, end]``; return dates may run up to
    ``end + max_nights``. Used to skip dates that cannot possibly produce a
    trip within the leave budget (e.g. a Tuesday departure with 0 leave days).
    """
    outbound: set[date] = set()
    inbound: set[date] = set()
    for d1 in date_range(start, end):
        for nights in range(min_nights, max_nights + 1):
            d2 = d1 + timedelta(days=nights)
            if rules.trip_dates_possible(d1, d2, budget):
                outbound.add(d1)
                inbound.add(d2)
    return sorted(outbound), sorted(inbound)


def describe_day(day: date) -> str:
    """Short human label, e.g. ``Fri 22 Jan``."""
    return f"{WEEKDAY_NAMES[day.weekday()][:3]} {day.day:d} {day:%b}"
