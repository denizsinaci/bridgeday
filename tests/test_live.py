"""Live smoke test against Google Flights (via fli). Deselected by default.

Run with:  pytest -m live
Makes a handful of requests; please do not run it in a loop.
"""

from datetime import date, timedelta

import pytest

from bridgeday.providers.base import Endpoint
from bridgeday.providers.fli_provider import FliProvider

pytestmark = pytest.mark.live


def _next_friday(weeks_ahead: int = 6) -> date:
    day = date.today() + timedelta(weeks=weeks_ahead)
    return day + timedelta(days=(4 - day.weekday()) % 7)


def test_single_pair_returns_flights_with_times():
    provider = FliProvider(currency="EUR")
    legs = provider.flights(Endpoint.of("MUC"), Endpoint.of("BCN"), _next_friday())
    assert legs, "expected at least one MUC→BCN itinerary"
    first = legs[0]
    assert first.price > 0 and first.currency == "EUR"
    assert first.departure.date() == _next_friday()
    assert first.segments and first.booking_url


def test_country_search_returns_several_airports():
    provider = FliProvider(currency="EUR")
    if not provider.supports_country("ES"):
        pytest.skip("fli page transport not available in this fli version")
    legs = provider.flights(Endpoint.of("MUC", "FRA"), Endpoint((), country="ES"), _next_friday())
    assert len({leg.destination for leg in legs}) >= 2
