from datetime import date, datetime, time

import pytest

from bridgeday.calendar import (
    LeaveRules,
    date_range,
    describe_day,
    feasible_dates,
    load_public_holidays,
)


@pytest.fixture(scope="module")
def bavaria() -> LeaveRules:
    return LeaveRules(holidays=load_public_holidays("DE", "BY", [2026, 2027]))


def dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def leave_dates(breakdown) -> list[str]:
    return [d.day.isoformat() for d in breakdown.leave_days]


# --- the examples from the spec ------------------------------------------------


def test_thursday_evening_to_tuesday_morning_costs_two_days():
    rules = LeaveRules()
    # Thu 2027-01-21 18:45 → Tue 2027-01-26 08:00: Fri + Mon cost leave.
    b = rules.leave_cost(dt("2027-01-21T18:45"), dt("2027-01-26T08:00"))
    assert b.total == 2
    assert leave_dates(b) == ["2027-01-22", "2027-01-25"]
    assert {d.reason for d in b.leave_days} == {"workday away"}
    assert [f.day.isoformat() for f in b.free_days] == ["2027-01-23", "2027-01-24"]


def test_thursday_morning_departure_costs_the_thursday_too():
    b = LeaveRules().leave_cost(dt("2027-01-21T09:15"), dt("2027-01-26T08:00"))
    assert b.total == 3
    assert leave_dates(b)[0] == "2027-01-21"
    assert "needs 18:30 or later" in b.leave_days[0].reason  # 17:00 + 0 min + 90 min


def test_late_return_costs_the_arrival_day():
    b = LeaveRules().leave_cost(dt("2027-01-22T18:30"), dt("2027-01-25T10:05"))
    assert leave_dates(b) == ["2027-01-25"]
    assert "after 08:30" in b.leave_days[0].reason


def test_boundaries_are_inclusive():
    rules = LeaveRules()  # work ends 17:00, 90 min check-in, home by 08:30
    exactly = rules.leave_cost(dt("2027-01-22T18:30"), dt("2027-01-25T08:30"))
    assert exactly.total == 0
    late = rules.leave_cost(dt("2027-01-22T18:29"), dt("2027-01-25T08:31"))
    assert late.total == 2


def test_access_time_moves_both_thresholds():
    rules = LeaveRules(work_end=time(17, 0), checkin_buffer_min=90, arrive_before=time(8, 30))
    # 180 min to the airport: 17:00 + 180 + 90 = 21:30 is the first free departure.
    assert rules.leave_cost(dt("2027-01-22T21:30"), dt("2027-01-24T20:00"), 180, 0).total == 0
    late = rules.leave_cost(dt("2027-01-22T21:29"), dt("2027-01-24T20:00"), 180, 0)
    assert leave_dates(late) == ["2027-01-22"]
    assert "17:00 + 180 min to the airport + 90 min check-in" in late.leave_days[0].reason
    # 60 min home from the airport: landing 07:30 is home at 08:30, still free.
    assert rules.leave_cost(dt("2027-01-22T21:30"), dt("2027-01-25T07:30"), 180, 60).total == 0
    b = rules.leave_cost(dt("2027-01-22T21:30"), dt("2027-01-25T07:31"), 180, 60)
    assert leave_dates(b) == ["2027-01-25"]
    assert "home by 08:31" in b.leave_days[0].reason
    # Different access times on the two sides (open-jaw at home).
    assert rules.free_departure_from(date(2027, 1, 22), 60) == dt("2027-01-22T19:30")
    assert rules.free_arrival_until(date(2027, 1, 25), 45) == dt("2027-01-25T07:45")


def test_earliest_reachable_departure_applies_every_day():
    rules = LeaveRules(earliest_start=time(6, 0))
    assert rules.earliest_departure(date(2027, 1, 23), 180) == dt("2027-01-23T09:00")
    assert not rules.reachable(dt("2027-01-23T08:59"), 180)  # Saturday, too early
    assert rules.reachable(dt("2027-01-23T09:00"), 180)
    assert rules.reachable(dt("2027-01-23T06:00"), 0)
    assert not rules.reachable(dt("2027-01-23T05:59"), 0)


def test_bavarian_epiphany_creates_a_free_bridge(bavaria):
    # 6 Jan 2027 is a Wednesday and a public holiday in Bavaria.
    assert date(2027, 1, 6).weekday() == 2
    assert "Epiphany" in bavaria.free_reason(date(2027, 1, 6)) or "Heilige" in (
        bavaria.free_reason(date(2027, 1, 6)) or ""
    )
    # Tue evening → Thu morning around the holiday: zero leave, holiday covered.
    b = bavaria.leave_cost(dt("2027-01-05T19:00"), dt("2027-01-07T07:45"))
    assert b.total == 0
    assert b.covers_free_day
    # Tue evening → Sun: Thu + Fri cost leave, the holiday saves one.
    b = bavaria.leave_cost(dt("2027-01-05T19:00"), dt("2027-01-10T21:00"))
    assert leave_dates(b) == ["2027-01-07", "2027-01-08"]


def test_epiphany_is_not_free_without_the_state():
    rules = LeaveRules(holidays=load_public_holidays("DE", None, [2027]))
    assert rules.is_workday(date(2027, 1, 6))


def test_dst_change_does_not_matter():
    # EU clocks go forward on Sun 28 Mar 2027; only local wall-clock times count.
    rules = LeaveRules()
    b = rules.leave_cost(dt("2027-03-26T18:30"), dt("2027-03-29T08:15"))
    assert b.total == 0
    # Clocks go back on Sun 31 Oct 2027.
    b = rules.leave_cost(dt("2027-10-29T18:45"), dt("2027-11-01T08:30"))
    assert b.total == 0


def test_year_boundary_uses_both_years_of_holidays(bavaria):
    # Wed 30 Dec 2026 evening → Sun 3 Jan 2027: only Thu 31 Dec costs leave
    # (New Year's Day is a holiday).
    b = bavaria.leave_cost(dt("2026-12-30T18:30"), dt("2027-01-03T22:00"))
    assert leave_dates(b) == ["2026-12-31"]
    assert any(f.day == date(2027, 1, 1) and "holiday" in f.reason for f in b.free_days)


def test_same_day_trip_is_rejected():
    with pytest.raises(ValueError, match="at least one night"):
        LeaveRules().leave_cost(dt("2027-01-22T06:00"), dt("2027-01-22T23:00"))


def test_overnight_return_counts_the_arrival_date():
    rules = LeaveRules()
    # Return leaves Sunday 23:10 and lands Monday 01:20: Monday is still free.
    b = rules.leave_cost(dt("2027-01-22T18:30"), dt("2027-01-25T01:20"))
    assert b.total == 0
    assert b.end == date(2027, 1, 25)


def test_custom_workdays_and_extra_days_off():
    # Works Tue–Sat; Monday is free, Saturday is a workday.
    rules = LeaveRules(workdays=frozenset({1, 2, 3, 4, 5}))
    b = rules.leave_cost(dt("2027-01-23T09:00"), dt("2027-01-25T20:00"))  # Sat → Mon
    assert leave_dates(b) == ["2027-01-23"]

    rules = LeaveRules(extra_days_off=frozenset({date(2027, 1, 25)}))
    b = rules.leave_cost(dt("2027-01-22T18:30"), dt("2027-01-26T07:00"))
    assert b.total == 0
    assert any(f.reason == "personal day off" for f in b.free_days)


def test_trip_without_free_day_is_flagged():
    b = LeaveRules().leave_cost(dt("2027-01-19T18:30"), dt("2027-01-21T08:00"))  # Tue→Thu
    assert b.total == 1
    assert not b.covers_free_day


# --- date-only bounds ---------------------------------------------------------------


def test_optimistic_and_pessimistic_bounds():
    rules = LeaveRules()
    fri, mon = date(2027, 1, 22), date(2027, 1, 25)
    assert rules.optimistic_leave(fri, mon) == 0
    assert rules.pessimistic_leave(fri, mon) == 2
    thu, tue = date(2027, 1, 21), date(2027, 1, 26)
    assert rules.optimistic_leave(thu, tue) == 2
    assert rules.pessimistic_leave(thu, tue) == 4


def test_trip_dates_possible():
    rules = LeaveRules()
    assert rules.trip_dates_possible(date(2027, 1, 22), date(2027, 1, 24), 0)
    assert not rules.trip_dates_possible(date(2027, 1, 19), date(2027, 1, 21), 5)  # no free day
    assert not rules.trip_dates_possible(date(2027, 1, 18), date(2027, 1, 24), 2)  # Mon→Sun
    assert not rules.trip_dates_possible(date(2027, 1, 22), date(2027, 1, 22), 2)


def test_feasible_dates_with_zero_leave_only_weekend_edges():
    out, ret = feasible_dates(LeaveRules(), date(2027, 1, 4), date(2027, 1, 31), 0, 1, 4)
    assert {d.weekday() for d in out} == {4, 5, 6}  # Fri, Sat, Sun
    assert {d.weekday() for d in ret} == {5, 6, 0}  # Sat, Sun, Mon
    assert max(ret) == date(2027, 2, 1)  # return may fall after the window


def test_feasible_dates_includes_holiday_bridges(bavaria):
    out, _ = feasible_dates(bavaria, date(2027, 1, 4), date(2027, 1, 8), 0, 1, 4)
    assert date(2027, 1, 5) in out  # Tue evening before Epiphany


def test_helpers():
    assert date_range(date(2027, 1, 30), date(2027, 2, 2))[-1] == date(2027, 2, 2)
    assert len(date_range(date(2027, 1, 30), date(2027, 2, 2))) == 4
    assert describe_day(date(2027, 1, 22)) == "Fri 22 Jan"
    assert load_public_holidays(None, None, [2027]) == {}
    with pytest.raises(ValueError):
        load_public_holidays("XX", None, [2027])
    with pytest.raises(ValueError):
        load_public_holidays("DE", "ZZ", [2027])


def test_free_reason_order():
    rules = LeaveRules(
        holidays={date(2027, 1, 23): "Test Day"}, extra_days_off=frozenset({date(2027, 1, 22)})
    )
    assert rules.free_reason(date(2027, 1, 23)) == "holiday: Test Day"  # holiday wins
    assert rules.free_reason(date(2027, 1, 24)) == "Sunday"
    assert rules.free_reason(date(2027, 1, 22)) == "personal day off"
    assert rules.free_reason(date(2027, 1, 21)) is None
    assert rules.work_end == time(17, 0)
    assert rules.checkin_buffer_min == 90
