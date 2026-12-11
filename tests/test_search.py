from datetime import date

import pytest
from fakes import FakeProvider, leg, load_fixture

from bridgeday.airports import AirportDB
from bridgeday.cache import Cache
from bridgeday.calendar import LeaveRules, load_public_holidays
from bridgeday.config import ConfigError, build_config
from bridgeday.models import HomeAccess
from bridgeday.output import nearest_holidays_hint, summary
from bridgeday.providers.base import CachingProvider, Endpoint
from bridgeday.search import (
    Candidate,
    LeaveCheck,
    SearchEngine,
    SearchResult,
    SearchStats,
    build_plan,
    estimate_access,
    make_rules,
    resolve_access,
)

TODAY = date(2026, 12, 1)


@pytest.fixture(scope="module")
def db() -> AirportDB:
    return AirportDB.load()


def make(db, legs, provider=None, rules=None, **overrides):
    values = {
        "origins": "NUE",
        "destinations": "ES",
        "leave": 2,
        "start": "2027-01-18",
        "end": "2027-01-31",
        "workers": 2,
    }
    values.update(overrides)
    cfg = build_config(values)
    rules = rules or LeaveRules()
    provider = provider or FakeProvider(legs)
    plan = build_plan(cfg, db, provider, rules, on=TODAY)
    return SearchEngine(cfg, provider, db, rules, plan), provider


# --- planning ------------------------------------------------------------------------


def test_plan_uses_one_country_query_per_date(db):
    engine, _ = make(db, [], origins="NUE,MUC")
    plan = engine.plan
    assert plan.homes == ["NUE", "MUC"]
    assert len(plan.dest_endpoints) == 1 and plan.dest_endpoints[0].country == "ES"
    assert plan.phase1_requests == len(plan.outbound_dates) + len(plan.return_dates)


def test_plan_chunks_airports_without_country_support(db):
    provider = FakeProvider([], countries=(), per_side=10)
    engine, _ = make(db, [], provider=provider)
    endpoints = engine.plan.dest_endpoints
    assert all(ep.country is None and len(ep.airports) <= 10 for ep in endpoints)
    assert sum(len(ep.airports) for ep in endpoints) == len(engine.plan.destinations)


def test_plan_radius_and_explicit_airports(db):
    engine, _ = make(db, [], home_radius_km=200, destinations="PMI,AGP,NUE")
    assert engine.plan.homes[0] == "NUE" and "MUC" in engine.plan.homes
    assert engine.plan.destinations == ["PMI", "AGP"]  # home airports are dropped


def test_plan_errors(db):
    with pytest.raises(ConfigError, match="Unknown home airport"):
        make(db, [], origins="QQQ")
    with pytest.raises(ConfigError, match="Unknown destination"):
        make(db, [], destinations="QQQ")
    with pytest.raises(ConfigError, match="No airports"):
        make(db, [], destinations="XX")


def test_plan_skips_impossible_dates(db):
    engine, _ = make(db, [], leave=0, max_nights=3)  # min 2 nights by default
    assert {d.weekday() for d in engine.plan.outbound_dates} == {4, 5}  # Fri, Sat
    engine, _ = make(db, [], leave=0, min_nights=1, max_nights=3)
    assert {d.weekday() for d in engine.plan.outbound_dates} == {4, 5, 6}


def test_make_rules_defaults_to_home_country(db):
    cfg = build_config({"origins": "NUE", "destinations": "ES", "leave": 1, "months": "2027-01"})
    rules, region = make_rules(cfg, db)
    assert region == "DE"
    assert date(2027, 1, 1) in rules.holidays and date(2027, 1, 6) not in rules.holidays
    cfg = build_config(
        {
            "origins": "NUE",
            "destinations": "ES",
            "leave": 1,
            "months": "2027-01",
            "holiday_country": "DE",
            "holiday_state": "BY",
        }
    )
    rules, region = make_rules(cfg, db)
    assert region == "DE-BY" and date(2027, 1, 6) in rules.holidays


# --- end-to-end with the fake provider ---------------------------------------------------


def test_simple_weekend(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T20:15", 30),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 40),
    ]
    engine, _ = make(db, legs)
    result = engine.run()
    assert len(result.trips) == 1
    trip = result.trips[0]
    assert trip.price == 70
    assert trip.leave.total == 0
    assert trip.nights == 2
    assert not trip.is_open_jaw
    assert result.best_by_leave[0] is not None


def test_open_jaw_at_destination(db):
    legs = [
        leg("NUE", "VLC", "2027-01-22T19:00", "2027-01-22T20:30", 20),
        leg("ALC", "NUE", "2027-01-25T06:00", "2027-01-25T08:20", 25),
        leg("VLC", "NUE", "2027-01-25T06:00", "2027-01-25T08:20", 120),
    ]
    trip = make(db, legs)[0].run().trips[0]
    assert (trip.outbound.destination, trip.inbound.origin) == ("VLC", "ALC")
    assert trip.destination_transfer is not None
    assert 110 < trip.destination_transfer.straight_km < 140
    # VLC → ALC ~175 road km: ~2h30 and ~€26, added to the €45 of flights.
    assert trip.transfer_cost == 26 and trip.flight_price == 45 and trip.price == 71
    assert trip.hours_between_flights == pytest.approx(57.5)  # Fri 20:30 → Mon 06:00
    assert trip.hours_at_destination == pytest.approx(55)
    assert "VLC → ALC ~175 km" in trip.destination_transfer.describe()


def test_open_jaw_at_home_needs_home_ground_km(db):
    legs = [
        leg("MUC", "PMI", "2027-01-22T19:00", "2027-01-22T20:15", 20),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 20),
    ]
    # Default 0 km: you must come back to the airport you left from.
    assert make(db, legs, origins="NUE,MUC")[0].run().trips == []
    trip = make(db, legs, origins="NUE,MUC", home_ground_km=300)[0].run().trips[0]
    assert trip.home_transfer is not None
    assert (trip.home_transfer.origin, trip.home_transfer.destination) == ("NUE", "MUC")
    result = make(db, legs, origins="NUE,MUC", home_ground_km=100)[0].run()
    assert result.trips == []


def test_destination_ground_km_limits_open_jaw(db):
    legs = [
        leg("NUE", "VLC", "2027-01-22T19:00", "2027-01-22T20:30", 20),
        leg("ALC", "NUE", "2027-01-24T20:00", "2027-01-24T22:20", 25),
    ]
    assert make(db, legs)[0].run().trips[0].price == 71  # incl. ~€26 transfer
    assert make(db, legs, dest_ground_km=175)[0].run().trips  # ~175 road km
    assert make(db, legs, dest_ground_km=170)[0].run().trips == []


def test_transfer_cost_can_make_the_same_airport_cheaper(db):
    legs = [
        leg("NUE", "VLC", "2027-01-22T19:00", "2027-01-22T20:30", 20),
        leg("ALC", "NUE", "2027-01-24T20:00", "2027-01-24T22:20", 25),
        leg("VLC", "NUE", "2027-01-24T20:00", "2027-01-24T22:20", 40),
    ]
    result = make(db, legs)[0].run()
    assert result.trips[0].inbound.origin == "VLC" and result.trips[0].price == 60
    open_jaw = next(t for t in result.trips if t.destination_transfer)
    assert open_jaw.price == 71  # €45 of flights + ~€26 to get from VLC to ALC


def test_verification_continues_while_cheaper_candidates_remain(db):
    legs = [
        # PMI looks cheapest in the sweep (€10 at 07:00), but with no leave the
        # only usable outbound is the €100 evening flight.
        leg("NUE", "PMI", "2027-01-22T07:00", "2027-01-22T09:15", 10, "FR1"),
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T21:15", 100, "FR2"),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 10, "FR3"),
        leg("NUE", "AGP", "2027-01-22T19:00", "2027-01-22T22:15", 30, "FR4"),
        leg("AGP", "NUE", "2027-01-24T20:00", "2027-01-24T23:15", 30, "FR5"),
    ]
    provider = FakeProvider(legs, area_limit=1)
    result = make(db, legs, provider=provider, leave=0, top=1, candidates=1)[0].run()
    # Round 1 verifies PMI (€110); AGP's estimate (€60) is lower, so round 2 runs.
    assert result.trips[0].outbound.destination == "AGP" and result.trips[0].price == 60


def test_transfer_time_counts_against_min_hours(db):
    legs = [
        leg("NUE", "VLC", "2027-01-22T19:00", "2027-01-22T20:30", 20),
        leg("ALC", "NUE", "2027-01-24T20:00", "2027-01-24T22:20", 10),
        leg("VLC", "NUE", "2027-01-24T20:00", "2027-01-24T22:20", 90),
    ]
    # 47.5 h between flights; the open-jaw trip loses 2.5 h to the transfer.
    trips = make(db, legs, min_hours=46)[0].run().trips
    assert [t.inbound.origin for t in trips] == ["VLC"]
    assert trips[0].hours_at_destination == pytest.approx(47.5)


def test_islands_are_never_combined(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T20:15", 10),
        leg("IBZ", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 10),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 90),
    ]
    trip = make(db, legs)[0].run().trips[0]
    assert trip.inbound.origin == "PMI" and trip.price == 100


def test_evening_flight_saves_a_leave_day(db):
    legs = [
        leg("NUE", "AGP", "2027-01-22T07:00", "2027-01-22T10:00", 20, "FR10"),
        leg("NUE", "AGP", "2027-01-22T19:00", "2027-01-22T22:00", 35, "FR11"),
        leg("AGP", "NUE", "2027-01-24T20:00", "2027-01-24T23:00", 30, "FR12"),
    ]
    # Area searches only show the cheapest flight; phase 3 finds the evening one.
    provider = FakeProvider(legs, area_limit=1)
    zero = make(db, legs, provider=provider, leave=0)[0].run()
    assert zero.trips[0].price == 65
    assert zero.trips[0].outbound.flight_codes == "FR11"
    assert zero.trips[0].leave.total == 0

    one = make(db, legs, leave=1)[0].run()
    trip = one.trips[0]
    assert (trip.price, trip.leave.total) == (50, 1)
    assert [(a.price, a.leave.total) for a in trip.alternatives] == [(65, 0)]
    assert one.best_by_leave[0].price == 65 and one.best_by_leave[1].price == 50


def test_trip_over_budget_is_dropped(db):
    legs = [  # Thu morning → Tue evening: 4 leave days
        leg("NUE", "AGP", "2027-01-21T07:00", "2027-01-21T10:00", 10),
        leg("AGP", "NUE", "2027-01-26T18:00", "2027-01-26T21:00", 10),
    ]
    assert make(db, legs, leave=3)[0].run().trips == []
    assert make(db, legs, leave=4)[0].run().trips[0].leave.total == 4


def test_trip_needs_a_free_day(db):
    legs = [  # Tue evening → Thu morning, no weekend or holiday
        leg("NUE", "AGP", "2027-01-19T19:00", "2027-01-19T22:00", 10),
        leg("AGP", "NUE", "2027-01-21T05:00", "2027-01-21T08:00", 10),
    ]
    assert make(db, legs, leave=2)[0].run().trips == []


def test_bavarian_holiday_bridge(db):
    rules = LeaveRules(holidays=load_public_holidays("DE", "BY", [2027]))
    legs = [
        leg("NUE", "AGP", "2027-01-05T19:00", "2027-01-05T22:00", 25),
        leg("AGP", "NUE", "2027-01-07T05:00", "2027-01-07T08:00", 25),
    ]
    engine, _ = make(db, legs, rules=rules, leave=0, start="2027-01-04", end="2027-01-10")
    trip = engine.run().trips[0]
    assert trip.leave.total == 0
    assert any("Epiphany" in f.reason for f in trip.leave.free_days)


def test_fixture_scenario_ranks_and_diversifies(db):
    legs = load_fixture("spain_jan2027.json")
    result = make(db, legs, origins="NUE,MUC", top=5)[0].run()
    prices = [t.price for t in result.trips]
    assert prices == sorted(prices)
    assert len(result.trips) == 5
    per_dates: dict = {}
    for t in result.trips:
        key = (t.start, t.inbound.departure.date())
        per_dates[key] = per_dates.get(key, 0) + 1
    assert max(per_dates.values()) <= 2
    for t in result.trips:
        assert t.leave.total <= 2 and t.leave.covers_free_day
    assert result.best_value is not None
    assert result.best_value.price_per_24h == min(
        v.price_per_24h for t in result.trips for v in (t, *t.alternatives)
    )


def test_phase3_falls_back_to_sweep_rows(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T20:15", 30),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 40),
    ]
    provider = FakeProvider(legs, fail_pairs={("NUE", "PMI"), ("PMI", "NUE")})
    result = make(db, legs, provider=provider)[0].run()
    assert result.trips[0].price == 70
    assert result.stats.phase3_failed == 0


def test_throttling_stops_the_search_early(db):
    provider = FakeProvider([], throttle=True)
    engine, _ = make(db, [], provider=provider, workers=1)
    result = engine.run()
    assert result.trips == []
    assert any("refused" in w for w in result.stats.warnings)
    assert len(provider.calls) < engine.stats.phase1_tasks


def test_cache_makes_second_run_free(db, tmp_path):
    legs = load_fixture("spain_jan2027.json")
    cache = Cache(tmp_path / "c.sqlite3")
    first = CachingProvider(FakeProvider(legs), cache)
    make(db, legs, provider=first)[0].run()
    assert first.requests > 0
    second_inner = FakeProvider(legs)
    second = CachingProvider(second_inner, Cache(tmp_path / "c.sqlite3"))
    result = make(db, legs, provider=second)[0].run()
    assert second.requests == 0 and second_inner.calls == []
    assert result.stats.cache_hits > 0 and result.trips


def test_select_caps_candidates_per_date_pair():
    d1, d2, d3 = date(2027, 1, 22), date(2027, 1, 24), date(2027, 1, 29)
    combos = [Candidate("NUE", f"A{i}", d1, i, f"A{i}", "NUE", d2, i, 0) for i in range(5)]
    combos += [Candidate("NUE", "B", d3, 50, "B", "NUE", d3, 50, 0)]
    chosen = SearchEngine.select(combos, k=10, per_dates=3)
    assert len(chosen) == 4
    assert SearchEngine.select(combos, k=2, per_dates=3) == combos[:2]
    assert SearchEngine.select(combos, k=10, per_dates=3, skip=set(combos[:3]))[0] == combos[3]


def test_endpoint_helpers():
    ep = Endpoint(("PMI", "AGP"), country="ES")
    assert ep.key == "country:ES" and "PMI" in ep and ep.label == "ES"
    assert Endpoint.of("NUE", "MUC").key == "MUC,NUE"


# --- home-airport access ------------------------------------------------------------------


def test_access_cost_is_added_and_can_change_the_winner(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T21:15", 40, "FR1"),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 40, "FR2"),
        leg("FMM", "PMI", "2027-01-23T12:00", "2027-01-23T14:15", 20, "FR3"),
        leg("PMI", "FMM", "2027-01-25T06:00", "2027-01-25T08:00", 20, "FR4"),
    ]
    common = {"origins": "NUE,FMM", "leave": 1}
    free = make(db, legs, **common, home_access="NUE=0:0,FMM=0:0")[0].run()
    assert free.trips[0].outbound.origin == "FMM" and free.trips[0].price == 40

    # No --home-access: FMM is ~180 km from NUE, so ~€35 and 3h15 each way.
    estimated = make(db, legs, **common)[0].run()
    assert estimated.trips[0].outbound.origin == "NUE" and estimated.trips[0].price == 80
    fmm = next(t for t in estimated.trips if t.outbound.origin == "FMM")
    assert fmm.access_estimated and fmm.access_cost == 70 and fmm.price == 110
    assert fmm.leave.total == 1  # lands Mon 08:00, home ~11:15

    priced = make(db, legs, **common, home_access="FMM=35:30,NUE=5:30")[0].run()
    best = priced.trips[0]
    assert best.outbound.origin == "NUE" and not best.access_estimated
    assert best.flight_price == 80 and best.access_costs == (5, 5) and best.price == 90
    fmm = next(t for t in priced.trips if t.outbound.origin == "FMM")
    assert fmm.access_cost == 70 and fmm.price == 110
    assert fmm.to_dict()["access_cost"] == 70


def test_access_estimate_formula():
    assert estimate_access(0) == HomeAccess(cost=0, minutes=20, estimated=True)
    # 100 km straight → 130 road km → 97.5 + 20 = 117.5 min → 120, €19.50 → €20.
    assert estimate_access(100) == HomeAccess(cost=20, minutes=120, estimated=True)
    assert estimate_access(179.4).minutes == 195


def test_access_defaults_are_measured_from_the_first_home_airport(db):
    cfg = build_config(
        {
            "origins": "NUE,MUC",
            "destinations": "ES",
            "leave": 1,
            "months": "2027-01",
            "home_access": "MUC=15:60",
        }
    )
    access = resolve_access(cfg, db, ["NUE", "MUC", "FMM"])
    assert access["NUE"] == HomeAccess(cost=0, minutes=20, estimated=True)
    assert access["MUC"] == HomeAccess(cost=15, minutes=60)  # given values win
    assert access["FMM"].estimated and access["FMM"].cost == 35  # ~180 km from NUE
    engine, _ = make(db, [], origins="NUE", home_access="NUE=5:30")
    assert engine.plan.access == {"NUE": HomeAccess(cost=5, minutes=30)}
    assert engine.plan.access_anchor == "NUE"


def test_default_local_access_moves_the_free_departure(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T18:45", "2027-01-22T21:00", 30),  # Fri
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 40),
    ]
    # ~20 min to NUE: 17:00 + 20 + 90 = 18:50, so 18:45 costs the Friday.
    assert make(db, legs, leave=0)[0].run().trips == []
    assert make(db, legs, leave=0, home_access="NUE=0:0")[0].run().trips[0].leave.total == 0


def test_access_time_shifts_the_free_departure(db):
    legs = [
        leg("FMM", "PMI", "2027-01-22T20:00", "2027-01-22T22:15", 20),  # Fri
        leg("PMI", "FMM", "2027-01-24T20:00", "2027-01-24T22:15", 20),
    ]
    # 0 min access: 17:00 + 90 min check-in → 20:00 is after work, no leave.
    assert make(db, legs, origins="FMM", leave=0)[0].run().trips[0].leave.total == 0
    # 180 min access: free only from 21:30, so Friday costs a day.
    assert make(db, legs, origins="FMM", leave=0, home_access="FMM=0:180")[0].run().trips == []
    trip = make(db, legs, origins="FMM", leave=1, home_access="FMM=0:180")[0].run().trips[0]
    assert [d.day.isoformat() for d in trip.leave.leave_days] == ["2027-01-22"]


def test_unreachable_early_departures_are_skipped(db):
    legs = [
        leg("FMM", "PMI", "2027-01-23T07:00", "2027-01-23T09:15", 10, "FR1"),  # Sat, too early
        leg("FMM", "PMI", "2027-01-23T10:00", "2027-01-23T12:15", 50, "FR2"),
        leg("PMI", "FMM", "2027-01-25T06:00", "2027-01-25T07:30", 20, "FR3"),
    ]
    with_access = make(db, legs, origins="FMM", leave=1, home_access="FMM=0:180")[0].run()
    assert with_access.trips[0].outbound.flight_codes == "FR2"  # 06:00 + 180 min = 09:00
    without = make(db, legs, origins="FMM", leave=1)[0].run()
    assert without.trips[0].outbound.flight_codes == "FR1"


def test_home_access_must_name_home_airports(db):
    with pytest.raises(ConfigError, match="not among the home airports"):
        make(db, [], home_access="BER=10:60")


# --- phase-1 refinement ---------------------------------------------------------------------


def _refine_legs():
    return [
        leg("NUE", "AGP", "2027-01-22T19:00", "2027-01-22T22:00", 25, "FR1"),
        leg("AGP", "NUE", "2027-01-24T20:00", "2027-01-24T23:00", 25, "FR2"),
        # A connection the whole-country search never shows.
        leg("MUC", "AGP", "2027-01-22T19:00", "2027-01-22T23:30", 10, "LH1", stops=1),
        leg("AGP", "MUC", "2027-01-24T18:00", "2027-01-24T22:30", 10, "LH2", stops=1),
    ]


def test_refinement_finds_connections_the_country_search_misses(db):
    hidden = {("MUC", "AGP"), ("AGP", "MUC")}
    provider = FakeProvider(_refine_legs(), hidden_in_country=hidden)
    no_access = "NUE=0:0,MUC=0:0"
    engine, _ = make(db, [], provider=provider, origins="NUE,MUC", home_access=no_access)
    result = engine.run()
    assert engine.plan.refined_airports == ["AGP"]
    assert result.stats.refine_tasks == 2  # one outbound date, one return date
    assert result.trips[0].price == 20 and result.trips[0].outbound.origin == "MUC"

    provider = FakeProvider(_refine_legs(), hidden_in_country=hidden)
    off = make(
        db, [], provider=provider, origins="NUE,MUC", home_access=no_access, refine_airports=0
    )[0].run()
    assert off.stats.refine_tasks == 0
    assert [t.price for t in off.trips] == [50]


def test_refinement_skips_airports_already_searched_alone(db):
    engine, _ = make(db, _refine_legs(), destinations="AGP")
    result = engine.run()
    assert result.stats.refine_tasks == 0 and engine.plan.refined_airports == []


# --- time at the destination ----------------------------------------------------------------


def _two_trips():
    return [
        # Fri evening → Sun evening: lands 21:15, back out Sun 20:00 → 46.75 h.
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T21:15", 40, "FR1"),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 40, "FR2"),
        # Sat late → Mon early: lands 23:30, back out Mon 05:30 → 30 h, cheaper.
        leg("NUE", "AGP", "2027-01-23T20:30", "2027-01-23T23:30", 30, "FR3"),
        leg("AGP", "NUE", "2027-01-25T05:30", "2027-01-25T08:00", 30, "FR4"),
    ]


def test_hours_at_destination_and_price_per_24h(db):
    result = make(db, _two_trips(), leave=0)[0].run()
    by_code = {t.outbound.flight_codes: t for t in result.trips}
    assert by_code["FR1"].hours_at_destination == pytest.approx(46.75)
    assert by_code["FR1"].price_per_24h == pytest.approx(80 * 24 / 46.75)
    assert by_code["FR3"].hours_at_destination == pytest.approx(30)
    assert by_code["FR3"].to_dict()["hours_at_destination"] == 30.0
    # Both span 3 calendar days, so per day FR3 (€60) would win; per 24 h on the
    # ground FR1 (€41) beats FR3 (€48).
    assert by_code["FR3"].price < by_code["FR1"].price
    assert result.best_value.outbound.flight_codes == "FR1"
    ranked = SearchEngine.rank(result.trips, sort="value")
    assert ranked[0].outbound.flight_codes == "FR1"


def test_min_hours_drops_short_stays(db):
    result = make(db, _two_trips(), leave=0, min_hours=36)[0].run()
    assert [t.outbound.flight_codes for t in result.trips] == ["FR1"]
    assert make(db, _two_trips(), leave=0, min_hours=48)[0].run().trips == []


def test_note_when_country_holidays_have_no_state(db):
    engine, _ = make(db, [], holiday_country="DE")
    assert any("Only nationwide DE holidays" in n and "--state" in n for n in engine.plan.notes)
    engine, _ = make(db, [], holiday_country="DE", holiday_state="BY")
    assert not any("nationwide" in n for n in engine.plan.notes)
    engine, _ = make(db, [])  # no --country-holidays given
    assert not any("nationwide" in n for n in engine.plan.notes)


# --- leave buckets in the summary ---------------------------------------------------------


def _bucket_legs():
    return [
        leg("NUE", "PMI", "2027-01-22T19:00", "2027-01-22T21:15", 10, "FR1"),  # Fri: 0 days
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 10, "FR2"),
        leg("NUE", "AGP", "2027-01-21T19:00", "2027-01-21T22:15", 30, "FR3"),  # Thu: 1 day
        leg("AGP", "NUE", "2027-01-24T20:00", "2027-01-24T23:15", 30, "FR4"),
        leg("NUE", "VLC", "2027-01-20T19:00", "2027-01-20T21:30", 40, "FR5"),  # Wed: 2 days
        leg("VLC", "NUE", "2027-01-24T20:00", "2027-01-24T22:20", 40, "FR6"),
    ]


def test_each_leave_bucket_gets_its_own_candidates_verified(db):
    # top=1 and candidates=1: the main round verifies only the cheapest trip
    # (0 leave days); the bucket round then checks 1, 2 and 3 days.
    result = make(db, _bucket_legs(), leave=3, top=1, candidates=1)[0].run()
    assert [t.price for t in result.trips] == [20]
    assert {n: t.price for n, t in result.best_by_leave.items()} == {0: 20, 1: 60, 2: 80}
    # Every candidate was verified, so the empty 3-day bucket is a real answer.
    assert all(c.exhaustive for c in result.leave_checks.values())
    text = "\n".join(line.plain for line in summary(result, result_config(3)).renderables)
    assert "Best with 3 leave days: nothing cheaper than with 0 days (€20)" in text


def test_bucket_round_finds_trips_that_cost_more_than_their_best_case(db):
    # Wed evening → Mon, landing 10:00: the best case is 2 days (Thu, Fri), the
    # real flights 3 (Monday too). The main round stops after the three cheapest.
    legs = [
        *_bucket_legs(),
        leg("NUE", "BCN", "2027-01-20T19:00", "2027-01-20T21:00", 50, "FR7"),
        leg("BCN", "NUE", "2027-01-25T08:00", "2027-01-25T10:00", 50, "FR8"),
    ]
    result = make(db, legs, leave=3, top=3, candidates=3)[0].run()
    assert [t.price for t in result.trips] == [20, 60, 80]
    assert result.best_by_leave[3].price == 100
    assert result.best_by_leave[3].outbound.destination == "BCN"


def result_config(leave):
    return build_config(
        {"origins": "NUE", "destinations": "ES", "leave": leave, "months": "2027-01"}
    )


def test_unchecked_leave_buckets_say_so(db):
    engine, _ = make(db, [])
    result = SearchResult(
        trips=[],
        best_by_leave={},
        best_value=None,
        plan=engine.plan,
        stats=SearchStats(),
        leave_checks={
            0: LeaveCheck(verified=0, cheapest_open=50),
            1: LeaveCheck(verified=4, cheapest_open=60),
            2: LeaveCheck(verified=7, cheapest_open=None),
        },
    )
    lines = [line.plain for line in summary(result, result_config(2)).renderables]
    assert lines[0] == "Best with 0 leave days: not checked"
    assert lines[1].startswith("Best with 1 leave day: not checked fully")
    assert lines[2] == "Best with 2 leave days: nothing found"


# --- holiday hint -----------------------------------------------------------------------------


def test_hint_names_the_nearest_weekday_holidays(db):
    cfg = build_config({"origins": "NUE", "destinations": "IT", "leave": 5, "months": "2027-04"})
    rules, _ = make_rules(cfg, db)
    assert nearest_holidays_hint(cfg, rules) == (
        "No weekday holidays in this window; nearest: Good Friday, Easter Monday (26–29 Mar)."
    )


def test_open_candidates_above_a_cheaper_trip_settle_the_bucket(db):
    engine, _ = make(db, _bucket_legs())
    two_days = engine.run().best_by_leave[2]  # €80
    result = SearchResult(
        trips=[two_days],
        best_by_leave={2: two_days},
        best_value=two_days,
        plan=engine.plan,
        stats=SearchStats(),
        leave_checks={
            0: LeaveCheck(verified=3, cheapest_open=None),
            1: LeaveCheck(verified=3, cheapest_open=None),
            2: LeaveCheck(verified=3, cheapest_open=None),
            3: LeaveCheck(verified=5, cheapest_open=95),  # can't beat €80 with 2 days
            4: LeaveCheck(verified=5, cheapest_open=70),  # could
        },
    )
    lines = [line.plain for line in summary(result, result_config(4)).renderables]
    assert lines[3] == "Best with 3 leave days: nothing cheaper than with 2 days (€80)"
    assert lines[4].startswith("Best with 4 leave days: not checked fully")
