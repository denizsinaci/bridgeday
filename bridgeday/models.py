"""Plain data models shared by the search engine, providers and output layer.

Runtime models are frozen dataclasses: the combine phase builds a lot of them
and they never need validation (user input is validated in :mod:`config`).
Every model has a ``to_dict`` that produces JSON-ready values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Segment:
    """One physical flight (takeoff to landing)."""

    airline: str  # IATA airline code, e.g. "FR"
    airline_name: str
    flight_number: str  # number only, e.g. "1131"
    origin: str
    destination: str
    departure: datetime  # local wall-clock time at ``origin``
    arrival: datetime  # local wall-clock time at ``destination``

    @property
    def code(self) -> str:
        return f"{self.airline}{self.flight_number}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "airline": self.airline,
            "airline_name": self.airline_name,
            "flight": self.code,
            "from": self.origin,
            "to": self.destination,
            "departure": self.departure.isoformat(timespec="minutes"),
            "arrival": self.arrival.isoformat(timespec="minutes"),
        }


@dataclass(frozen=True, slots=True)
class Leg:
    """A one-way itinerary (one ticket) in one direction, possibly with stops."""

    origin: str
    destination: str
    departure: datetime  # local time at origin
    arrival: datetime  # local time at destination
    price: float
    currency: str
    stops: int
    duration_min: int
    segments: tuple[Segment, ...] = ()
    airline: str = ""  # display name of the main carrier
    booking_url: str | None = None

    @property
    def flight_codes(self) -> str:
        return " + ".join(s.code for s in self.segments)

    @property
    def key(self) -> tuple[str, str, str]:
        """Identity of the itinerary regardless of price."""
        return (self.origin, self.destination, self.flight_codes or self.departure.isoformat())

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.origin,
            "to": self.destination,
            "departure": self.departure.isoformat(timespec="minutes"),
            "arrival": self.arrival.isoformat(timespec="minutes"),
            "price": self.price,
            "currency": self.currency,
            "stops": self.stops,
            "duration_min": self.duration_min,
            "airline": self.airline,
            "flights": self.flight_codes,
            "segments": [s.to_dict() for s in self.segments],
            "booking_url": self.booking_url,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Leg:
        """Inverse of :meth:`to_dict`, used by the on-disk cache."""
        segments = tuple(
            Segment(
                airline=s["airline"],
                airline_name=s.get("airline_name", s["airline"]),
                flight_number=s["flight"][len(s["airline"]) :],
                origin=s["from"],
                destination=s["to"],
                departure=datetime.fromisoformat(s["departure"]),
                arrival=datetime.fromisoformat(s["arrival"]),
            )
            for s in data.get("segments", [])
        )
        return cls(
            origin=data["from"],
            destination=data["to"],
            departure=datetime.fromisoformat(data["departure"]),
            arrival=datetime.fromisoformat(data["arrival"]),
            price=float(data["price"]),
            currency=data.get("currency") or "",
            stops=int(data.get("stops", max(len(segments) - 1, 0))),
            duration_min=int(data.get("duration_min", 0)),
            segments=segments,
            airline=data.get("airline", ""),
            booking_url=data.get("booking_url"),
        )


@dataclass(frozen=True, slots=True)
class DayPrice:
    """Cheapest known one-way price for an airport pair on a departure day."""

    origin: str
    destination: str
    day: date
    price: float
    currency: str = ""


@dataclass(frozen=True, slots=True)
class LeaveDay:
    """A date that costs (or would cost) a day of leave, and why."""

    day: date
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"date": self.day.isoformat(), "reason": self.reason}


@dataclass(frozen=True, slots=True)
class FreeDay:
    """A non-working date inside the trip (weekend, holiday or personal day off)."""

    day: date
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"date": self.day.isoformat(), "reason": self.reason}


@dataclass(frozen=True, slots=True)
class LeaveBreakdown:
    """How many leave days a trip costs, date by date."""

    start: date  # outbound departure date (D1)
    end: date  # return arrival date (D2)
    leave_days: tuple[LeaveDay, ...] = ()
    free_days: tuple[FreeDay, ...] = ()

    @property
    def total(self) -> int:
        return len(self.leave_days)

    @property
    def covers_free_day(self) -> bool:
        return bool(self.free_days)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "leave_days": [d.to_dict() for d in self.leave_days],
            "free_days": [d.to_dict() for d in self.free_days],
        }


@dataclass(frozen=True, slots=True)
class GroundTransfer:
    """A land connection between two airports (open-jaw)."""

    origin: str
    destination: str
    straight_km: float

    @property
    def road_km_estimate(self) -> int:
        # Straight-line distance times a typical detour factor.
        return int(self.straight_km * 1.3 / 5 + 0.5) * 5

    def describe(self) -> str:
        return f"{self.origin} → {self.destination}, ~{self.road_km_estimate} km by land"

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.origin,
            "to": self.destination,
            "straight_line_km": round(self.straight_km),
            "estimated_road_km": self.road_km_estimate,
        }


@dataclass(frozen=True, slots=True)
class Trip:
    """A verified getaway: two one-way tickets plus the leave they cost.

    ``access_costs`` is what getting to and from the home airports costs
    (home → outbound airport, return airport → home), from ``--home-access``.
    """

    outbound: Leg
    inbound: Leg
    leave: LeaveBreakdown
    destination_transfer: GroundTransfer | None = None
    home_transfer: GroundTransfer | None = None
    alternatives: tuple[Trip, ...] = field(default=())
    access_costs: tuple[float, float] = (0.0, 0.0)

    @property
    def flight_price(self) -> float:
        return round(self.outbound.price + self.inbound.price, 2)

    @property
    def access_cost(self) -> float:
        return round(sum(self.access_costs), 2)

    @property
    def price(self) -> float:
        """Total: both flights plus home-airport access."""
        return round(self.flight_price + self.access_cost, 2)

    @property
    def currency(self) -> str:
        return self.outbound.currency or self.inbound.currency

    @property
    def start(self) -> date:
        return self.outbound.departure.date()

    @property
    def end(self) -> date:
        return self.inbound.arrival.date()

    @property
    def nights(self) -> int:
        return (self.inbound.departure.date() - self.outbound.departure.date()).days

    @property
    def days_away(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def price_per_day(self) -> float:
        return self.price / max(self.days_away, 1)

    @property
    def is_open_jaw(self) -> bool:
        return self.destination_transfer is not None or self.home_transfer is not None

    @property
    def key(self) -> tuple[Any, ...]:
        """Identity used to de-duplicate trips (same tickets)."""
        return (self.outbound.key, self.inbound.key)

    def to_dict(self) -> dict[str, Any]:
        return {
            "price": self.price,
            "flight_price": self.flight_price,
            "access_cost": self.access_cost,
            "currency": self.currency,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "nights": self.nights,
            "days_away": self.days_away,
            "price_per_day": round(self.price_per_day, 2),
            "leave": self.leave.to_dict(),
            "outbound": self.outbound.to_dict(),
            "return": self.inbound.to_dict(),
            "destination_transfer": (
                self.destination_transfer.to_dict() if self.destination_transfer else None
            ),
            "home_transfer": self.home_transfer.to_dict() if self.home_transfer else None,
            "alternatives": [a.to_dict() for a in self.alternatives],
        }
