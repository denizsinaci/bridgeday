"""Test doubles: a provider that serves fixture flights, no network."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from bridgeday.models import Leg, Segment
from bridgeday.providers.base import BaseProvider, Endpoint, ProviderError

FIXTURES = Path(__file__).parent / "fixtures"


def leg(
    origin: str, dest: str, dep: str, arr: str, price: float, code: str = "FR1", stops: int = 0
) -> Leg:
    departure, arrival = datetime.fromisoformat(dep), datetime.fromisoformat(arr)
    airline, number = code[:2], code[2:]
    return Leg(
        origin=origin,
        destination=dest,
        departure=departure,
        arrival=arrival,
        price=price,
        currency="EUR",
        stops=stops,
        duration_min=int((arrival - departure).total_seconds() // 60),
        segments=(Segment(airline, "Test Air", number, origin, dest, departure, arrival),),
        airline="Test Air",
        booking_url=f"https://example.invalid/{code}",
    )


def load_fixture(name: str) -> list[Leg]:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return [leg(**row) for row in data]


class FakeProvider(BaseProvider):
    """Serves a fixed list of legs.

    * ``area_limit``: for multi-airport/country queries, return only the
      cheapest ``area_limit`` legs per airport pair (mimics Google's lossy
      area searches); single-pair queries return everything.
    * ``hidden_in_country``: legs on these (origin, dest) pairs never show up in
      whole-country queries (Google's area searches miss connections).
    * ``fail_pairs``: single-pair queries for these (origin, dest) raise.
    * ``throttle``: every query raises a throttling error.
    """

    name = "fake"
    max_airports_per_side = 10

    def __init__(
        self,
        legs: list[Leg],
        countries: tuple[str, ...] = ("ES", "PT"),
        area_limit: int | None = None,
        fail_pairs: set[tuple[str, str]] | None = None,
        throttle: bool = False,
        per_side: int = 10,
        hidden_in_country: set[tuple[str, str]] | None = None,
    ):
        self.hidden_in_country = hidden_in_country or set()
        self.legs = legs
        self.countries = countries
        self.area_limit = area_limit
        self.fail_pairs = fail_pairs or set()
        self.throttle = throttle
        self.max_airports_per_side = per_side
        self.calls: list[tuple[str, str, date]] = []

    def supports_country(self, country: str) -> bool:
        return country in self.countries

    def flights(self, origin: Endpoint, dest: Endpoint, day: date) -> list[Leg]:
        self.calls.append((origin.key, dest.key, day))
        if self.throttle:
            raise ProviderError("throttled", throttled=True)
        single = (
            len(origin.airports) == 1
            and len(dest.airports) == 1
            and not (origin.country or dest.country)
        )
        if single and (origin.airports[0], dest.airports[0]) in self.fail_pairs:
            raise ProviderError("boom")
        found = [
            leg
            for leg in self.legs
            if leg.departure.date() == day and leg.origin in origin and leg.destination in dest
        ]
        if origin.country or dest.country:
            found = [x for x in found if (x.origin, x.destination) not in self.hidden_in_country]
        if not single and self.area_limit is not None:
            by_pair: dict[tuple[str, str], list[Leg]] = {}
            for item in sorted(found, key=lambda x: x.price):
                by_pair.setdefault((item.origin, item.destination), []).append(item)
            found = [x for items in by_pair.values() for x in items[: self.area_limit]]
        return found
