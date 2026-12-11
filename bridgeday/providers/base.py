"""Flight data provider interface, plus caching and rate-limiting helpers.

A provider answers two questions:

* ``day_prices(origin, dest, start, end)``: the cheapest one-way price per
  airport pair and departure day (used by the calendar sweep);
* ``flights(origin, dest, day)``: actual itineraries with times (used to
  verify candidates).

``origin`` and ``dest`` are :class:`Endpoint` objects: a set of airports, or
"anywhere in country X". A provider that can search several airports (or a
whole country) in one request advertises it through
``max_airports_per_side`` and ``supports_country``; the search engine plans
its requests accordingly. A provider limited to single airport pairs sets
``max_airports_per_side = 1``.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Protocol, runtime_checkable

from bridgeday.cache import Cache
from bridgeday.calendar import date_range
from bridgeday.models import DayPrice, Leg


class ProviderError(RuntimeError):
    """A request failed. ``throttled`` marks answers that suggest rate limiting/blocking."""

    def __init__(self, message: str, *, throttled: bool = False):
        super().__init__(message)
        self.throttled = throttled


@dataclass(frozen=True, slots=True)
class Endpoint:
    """One side of a one-way search.

    ``airports`` always lists the concrete airports that count as a match.
    When ``country`` is set the provider may search the whole country in one
    request instead of naming each airport (results outside ``airports`` are
    dropped by the engine).
    """

    airports: tuple[str, ...]
    country: str | None = None

    @classmethod
    def of(cls, *airports: str) -> Endpoint:
        return cls(tuple(airports))

    @property
    def key(self) -> str:
        if self.country:
            return f"country:{self.country}"
        return ",".join(sorted(self.airports))

    @property
    def label(self) -> str:
        return self.country if self.country else ",".join(self.airports)

    def __contains__(self, iata: object) -> bool:
        return iata in self.airports


@runtime_checkable
class FlightProvider(Protocol):
    """What the search engine needs from a data source."""

    name: str
    max_airports_per_side: int

    def supports_country(self, country: str) -> bool:
        """Can ``Endpoint(country=...)`` be searched in a single request?"""
        ...

    def flights(self, origin: Endpoint, dest: Endpoint, day: date) -> list[Leg]:
        """One-way itineraries departing on ``day`` (local date at the origin)."""
        ...

    def day_prices(
        self, origin: Endpoint, dest: Endpoint, start: date, end: date
    ) -> list[DayPrice]:
        """Cheapest price per (origin airport, destination airport, day)."""
        ...

    @property
    def cache_namespace(self) -> str:
        """String that changes whenever results would differ (options, version)."""
        ...


def cheapest_by_pair(legs: Iterable[Leg], day: date) -> list[DayPrice]:
    """Reduce itineraries to the cheapest price per airport pair."""
    best: dict[tuple[str, str], Leg] = {}
    for leg in legs:
        key = (leg.origin, leg.destination)
        if key not in best or leg.price < best[key].price:
            best[key] = leg
    return [
        DayPrice(origin=o, destination=d, day=day, price=leg.price, currency=leg.currency)
        for (o, d), leg in sorted(best.items())
    ]


def restrict(legs: Iterable[Leg], origin: Endpoint, dest: Endpoint) -> list[Leg]:
    """Keep only itineraries between the endpoints' airports."""
    return [leg for leg in legs if leg.origin in origin and leg.destination in dest]


class BaseProvider:
    """Mixin implementing ``day_prices`` on top of ``flights``."""

    name = "base"
    max_airports_per_side = 1

    def supports_country(self, country: str) -> bool:
        return False

    @property
    def cache_namespace(self) -> str:
        return self.name

    def flights(self, origin: Endpoint, dest: Endpoint, day: date) -> list[Leg]:
        raise NotImplementedError

    def day_prices(
        self, origin: Endpoint, dest: Endpoint, start: date, end: date
    ) -> list[DayPrice]:
        out: list[DayPrice] = []
        for day in date_range(start, end):
            out.extend(
                cheapest_by_pair(restrict(self.flights(origin, dest, day), origin, dest), day)
            )
        return out


class RateLimiter:
    """Enforce a minimum interval between request starts, across threads."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        if self.min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self.min_interval
        delay = start - now
        if delay > 0:
            time.sleep(delay)


class CachingProvider(BaseProvider):
    """Wrap a provider with an in-memory memo and an optional on-disk cache.

    Only successful answers are cached (an empty list is a valid answer:
    "no flights that day"); errors propagate and are retried next time.
    """

    def __init__(self, inner: FlightProvider, cache: Cache | None = None):
        self.inner = inner
        self.cache = cache
        self.name = inner.name
        self.max_airports_per_side = inner.max_airports_per_side
        self._memo: dict[str, list[Leg]] = {}
        self._memo_lock = threading.Lock()
        self.requests = 0  # calls that reached the inner provider
        self.cache_hits = 0

    def supports_country(self, country: str) -> bool:
        return self.inner.supports_country(country)

    @property
    def cache_namespace(self) -> str:
        return self.inner.cache_namespace

    def cache_key(self, origin: Endpoint, dest: Endpoint, day: date) -> str:
        raw = f"{self.cache_namespace}|{origin.key}|{dest.key}|{day.isoformat()}"
        return "flights:" + hashlib.sha1(raw.encode()).hexdigest()

    def is_cached(self, origin: Endpoint, dest: Endpoint, day: date) -> bool:
        key = self.cache_key(origin, dest, day)
        with self._memo_lock:
            if key in self._memo:
                return True
        return self.cache is not None and self.cache.get(key) is not None

    def flights(self, origin: Endpoint, dest: Endpoint, day: date) -> list[Leg]:
        key = self.cache_key(origin, dest, day)
        with self._memo_lock:
            if key in self._memo:
                return self._memo[key]
        if self.cache is not None:
            stored = self.cache.get(key)
            if stored is not None:
                legs = [Leg.from_dict(d) for d in stored]
                with self._memo_lock:
                    self._memo[key] = legs
                self.cache_hits += 1
                return legs
        self.requests += 1
        legs = self.inner.flights(origin, dest, day)
        with self._memo_lock:
            self._memo[key] = legs
        if self.cache is not None:
            self.cache.set(key, [leg.to_dict() for leg in legs])
        return legs
