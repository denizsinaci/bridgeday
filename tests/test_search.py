from datetime import date

import pytest
from fakes import FakeProvider, leg, load_fixture

from bridgeday.airports import AirportDB
from bridgeday.cache import Cache
from bridgeday.calendar import LeaveRules, load_public_holidays
from bridgeday.config import ConfigError, build_config
from bridgeday.providers.base import CachingProvider, Endpoint
from bridgeday.search import Candidate, SearchEngine, build_plan, make_rules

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
    engine, _ = make(db, [], leave=0, max_nights=3)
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
        leg("NUE", "PMI", "2027-01-22T18:00", "2027-01-22T20:15", 30),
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
        leg("NUE", "VLC", "2027-01-22T18:00", "2027-01-22T20:30", 20),
        leg("ALC", "NUE", "2027-01-25T06:00", "2027-01-25T08:20", 25),
        leg("VLC", "NUE", "2027-01-25T06:00", "2027-01-25T08:20", 120),
    ]
    trip = make(db, legs)[0].run().trips[0]
    assert (trip.outbound.destination, trip.inbound.origin) == ("VLC", "ALC")
    assert trip.price == 45
    assert trip.destination_transfer is not None
    assert 110 < trip.destination_transfer.straight_km < 140
    assert "VLC → ALC" in trip.destination_transfer.describe()


def test_open_jaw_at_home_respects_max_ground_km(db):
    legs = [
        leg("MUC", "PMI", "2027-01-22T18:00", "2027-01-22T20:15", 20),
        leg("PMI", "NUE", "2027-01-24T20:00", "2027-01-24T22:15", 20),
    ]
    trip = make(db, legs, origins="NUE,MUC")[0].run().trips[0]
    assert trip.home_transfer is not None
    assert (trip.home_transfer.origin, trip.home_transfer.destination) == ("NUE", "MUC")
    result = make(db, legs, origins="NUE,MUC", max_ground_km=100)[0].run()
    assert result.trips == []


def test_islands_are_never_combined(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T18:00", "2027-01-22T20:15", 10),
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
    assert result.best_value.price_per_day == min(
        v.price_per_day for t in result.trips for v in (t, *t.alternatives)
    )


def test_phase3_falls_back_to_sweep_rows(db):
    legs = [
        leg("NUE", "PMI", "2027-01-22T18:00", "2027-01-22T20:15", 30),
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
