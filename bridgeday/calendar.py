"""Workdays, public holidays and the leave-cost calculation.

The rules (see the README for the user-facing version):

* Free days are weekends (anything not in ``workdays``), public holidays for
  the configured country/subdivision, and personal ``extra_days_off``.
* Every workday strictly between the outbound departure date ``D1`` and the
  return arrival date ``D2`` costs one leave day.
* ``D1``, if a workday, is free when you can finish work and still make the
  flight: ``departure - access time - check-in buffer >= work_end``.
  Otherwise it costs a day.
* ``D2``, if a workday, is free when you are back early enough:
  ``arrival + access time <= arrive_before``. Otherwise it costs a day.
* On any day, an outbound flight is only possible if it leaves at or after
  ``earliest_start + access time`` (you cannot leave home before
  ``earliest_start``).
* A trip must last at least one night (``D1 != D2``) and must contain at least
  one free day in ``[D1, D2]``.

"Access time" is the per-home-airport travel time between home and that
airport (``--home-access``); it is zero for airports without a setting.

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
    return _holiday_calendar(code, subdiv, years, "en")


#: The ``holidays`` package's language code for each bridgeday language.
HOLIDAY_LANGUAGES = {"en": "en_US", "de": "de", "tr": "tr"}


def _holiday_calendar(
    code: str, subdiv: str | None, years: Iterable[int], lang: str
) -> dict[date, str]:
    import holidays as holidays_lib

    available = holidays_lib.list_localized_countries().get(code, [])
    wanted = HOLIDAY_LANGUAGES.get(lang, "en_US")
    # Without a translation the package silently uses the country's own
    # language, so fall back to English explicitly.
    language = next((x for x in (wanted, "en_US") if x in available), None)
    calendar = holidays_lib.country_holidays(
        code, subdiv=subdiv, years=list(years), language=language
    )
    return {d: str(name) for d, name in sorted(calendar.items())}


def holiday_names(
    region: str | None, days: Iterable[date], langs: Iterable[str]
) -> dict[date, dict[str, str]]:
    """Names of the public holidays on ``days`` in each language, for a region like ``DE-BY``.

    Falls back to English where the ``holidays`` package has no translation.
    """
    wanted = sorted(set(days))
    if not region or not wanted:
        return {}
    country, _, subdiv = region.partition("-")
    years = sorted({d.year for d in wanted})
    names: dict[date, dict[str, str]] = {d: {} for d in wanted}
    for lang in langs:
        calendar = _holiday_calendar(country, subdiv or None, years, lang)
        for d in wanted:
            if d in calendar:
                names[d][lang] = calendar[d]
    return {d: n for d, n in names.items() if n}


@dataclass(frozen=True)
class LeaveRules:
    """Everything needed to price a trip in leave days."""

    workdays: frozenset[int] = DEFAULT_WORKDAYS
    holidays: dict[date, str] = field(default_factory=dict)
    extra_days_off: frozenset[date] = frozenset()
    work_end: time = time(17, 0)
    checkin_buffer_min: int = 90
    arrive_before: time = time(8, 30)
    earliest_start: time = time(6, 0)

    def free_reason(self, day: date) -> str | None:
        """Why ``day`` is free, or ``None`` if it is a normal workday."""
        kind = self.free_kind(day)
        if kind == "holiday":
            return f"holiday: {self.holidays[day]}"
        if kind == "weekend":
            return WEEKDAY_NAMES[day.weekday()]
        if kind == "dayoff":
            return "personal day off"
        return None

    def free_kind(self, day: date) -> str | None:
        """``holiday``, ``weekend`` (any non-workday), ``dayoff`` or ``None`` for a workday."""
        if day in self.holidays:
            return "holiday"
        if day.weekday() not in self.workdays:
            return "weekend"
        if day in self.extra_days_off:
            return "dayoff"
        return None

    def is_free(self, day: date) -> bool:
        return self.free_reason(day) is not None

    def is_workday(self, day: date) -> bool:
        return not self.is_free(day)

    # -- exact cost --------------------------------------------------------

    def free_departure_from(self, day: date, access_min: int = 0) -> datetime:
        """Earliest departure on ``day`` that costs no leave on a workday."""
        return datetime.combine(day, self.work_end) + timedelta(
            minutes=access_min + self.checkin_buffer_min
        )

    def free_arrival_until(self, day: date, access_min: int = 0) -> datetime:
        """Latest landing on ``day`` that costs no leave on a workday."""
        return datetime.combine(day, self.arrive_before) - timedelta(minutes=access_min)

    def earliest_departure(self, day: date, access_min: int = 0) -> datetime:
        """Earliest outbound departure you can reach on ``day``, workday or not."""
        return datetime.combine(day, self.earliest_start) + timedelta(minutes=access_min)

    def reachable(self, departure: datetime, access_min: int = 0) -> bool:
        return departure >= self.earliest_departure(departure.date(), access_min)

    def leave_cost(
        self,
        departure: datetime,
        arrival: datetime,
        out_access_min: int = 0,
        ret_access_min: int = 0,
    ) -> LeaveBreakdown:
        """Exact leave cost of leaving at ``departure`` and getting home at ``arrival``.

        ``departure`` is the outbound departure (local time at the home
        airport); ``arrival`` the return arrival (local time at the home
        airport it lands at). ``out_access_min``/``ret_access_min`` are the
        travel times between home and those two airports.
        """
        d1, d2 = departure.date(), arrival.date()
        if d2 <= d1:
            raise ValueError("a trip must last at least one night (return date after departure)")
        leave: list[LeaveDay] = []
        free: list[FreeDay] = []
        for day in date_range(d1, d2):
            reason = self.free_reason(day)
            kind = self.free_kind(day)
            if reason is not None and kind is not None:
                free.append(FreeDay(day, reason, kind))
                continue
            if day == d1:
                needed = self.free_departure_from(day, out_access_min)
                if departure < needed:
                    params = {
                        "departs": f"{departure:%H:%M}",
                        "work_end": f"{self.work_end:%H:%M}",
                        "access": out_access_min,
                        "checkin": self.checkin_buffer_min,
                        "needed": f"{needed:%H:%M}",
                    }
                    text = (
                        "outbound departs {departs}; after work ({work_end} + {access} min to"
                        " the airport + {checkin} min check-in) needs {needed} or later"
                    )
                    leave.append(LeaveDay(day, text.format(**params), "departure", params))
            elif day == d2:
                latest = self.free_arrival_until(day, ret_access_min)
                if arrival > latest:
                    home = arrival + timedelta(minutes=ret_access_min)
                    params = {
                        "lands": f"{arrival:%H:%M}",
                        "home": f"{home:%H:%M}",
                        "access": ret_access_min,
                        "arrive_before": f"{self.arrive_before:%H:%M}",
                    }
                    text = (
                        "return lands {lands}, home by {home} ({access} min from the airport),"
                        " after {arrive_before}"
                    )
                    leave.append(LeaveDay(day, text.format(**params), "return", params))
            else:
                leave.append(LeaveDay(day, "workday away", "away"))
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
