"""Plain data models shared by the search engine, providers and output layer.

Runtime models are frozen dataclasses: the combine phase builds a lot of them
and they never need validation (user input is validated in :mod:`config`).
Every model has a ``to_dict`` that produces JSON-ready values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

#: Ground-travel estimate shared by home access and destination transfers:
#: road km = straight line × ROAD_FACTOR (rounded to 5 km, the figure shown),
#: time = road km at GROUND_SPEED_KMH + GROUND_BASE_MINUTES (rounded to 5 min),
#: cost = GROUND_COST_PER_KM per road km (rounded to whole units).
ROAD_FACTOR = 1.3
GROUND_SPEED_KMH = 80
GROUND_BASE_MINUTES = 20
GROUND_COST_PER_KM = 0.15


def road_km_estimate(straight_km: float) -> int:
    """Estimated road distance for a straight-line distance, rounded to 5 km."""
    return int(max(straight_km, 0.0) * ROAD_FACTOR / 5 + 0.5) * 5


def ground_minutes(road_km: float) -> int:
    return int((road_km / GROUND_SPEED_KMH * 60 + GROUND_BASE_MINUTES) / 5 + 0.5) * 5


def ground_cost(road_km: float) -> float:
    return float(int(road_km * GROUND_COST_PER_KM + 0.5))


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
    """A date that costs (or would cost) a day of leave, and why.

    ``reason`` is the English explanation; ``kind`` (``departure``, ``return``
    or ``away``) and ``params`` (the times in it) let other languages say the same.
    """

    day: date
    reason: str
    kind: str = "away"
    params: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.day.isoformat(),
            "reason": self.reason,
            "kind": self.kind,
            "params": dict(self.params),
        }


@dataclass(frozen=True, slots=True)
class FreeDay:
    """A non-working date inside the trip (weekend, holiday or personal day off).

    ``kind`` is ``weekend``, ``holiday`` or ``dayoff``.
    """

    day: date
    reason: str
    kind: str = "weekend"

    def to_dict(self) -> dict[str, Any]:
        return {"date": self.day.isoformat(), "reason": self.reason, "kind": self.kind}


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
class HomeAccess:
    """Getting between home and a home airport: cost per direction, minutes.

    ``estimated`` marks values bridgeday derived from the distance, as opposed
    to values given with ``--home-access``.
    """

    cost: float = 0.0
    minutes: int = 0
    estimated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"cost": self.cost, "minutes": self.minutes, "estimated": self.estimated}


NO_ACCESS = HomeAccess()


@dataclass(frozen=True, slots=True)
class GroundTransfer:
    """A land connection between two airports (open-jaw), with estimated
    road distance, travel time and cost (see :func:`road_km_estimate`)."""

    origin: str
    destination: str
    straight_km: float

    @property
    def road_km_estimate(self) -> int:
        return road_km_estimate(self.straight_km)

    @property
    def minutes(self) -> int:
        return ground_minutes(self.road_km_estimate)

    @property
    def cost(self) -> float:
        return ground_cost(self.road_km_estimate)

    def describe(self, currency: str = "EUR") -> str:
        hours, rest = divmod(self.minutes, 60)
        return (
            f"{self.origin} → {self.destination} ~{self.road_km_estimate} km, "
            f"~{hours}h{rest:02d}, ~{self.cost:g} {currency}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.origin,
            "to": self.destination,
            "straight_line_km": round(self.straight_km),
            "estimated_road_km": self.road_km_estimate,
            "estimated_minutes": self.minutes,
            "estimated_cost": self.cost,
        }


@dataclass(frozen=True, slots=True)
class Trip:
    """A verified getaway: two one-way tickets plus the leave they cost.

    ``access`` is getting to and from the home airports (home → outbound
    airport, return airport → home), from ``--home-access`` or estimated.
    """

    outbound: Leg
    inbound: Leg
    leave: LeaveBreakdown
    destination_transfer: GroundTransfer | None = None
    home_transfer: GroundTransfer | None = None
    alternatives: tuple[Trip, ...] = field(default=())
    access: tuple[HomeAccess, HomeAccess] = (NO_ACCESS, NO_ACCESS)

    @property
    def access_costs(self) -> tuple[float, float]:
        return (self.access[0].cost, self.access[1].cost)

    @property
    def access_estimated(self) -> bool:
        return any(a.estimated for a in self.access)

    @property
    def flight_price(self) -> float:
        return round(self.outbound.price + self.inbound.price, 2)

    @property
    def access_cost(self) -> float:
        return round(sum(self.access_costs), 2)

    @property
    def transfer_cost(self) -> float:
        """Estimated cost of the ground transfer at the destination (open-jaw)."""
        return self.destination_transfer.cost if self.destination_transfer else 0.0

    @property
    def price(self) -> float:
        """Total: both flights, home-airport access and the destination transfer."""
        return round(self.flight_price + self.access_cost + self.transfer_cost, 2)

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
    def hours_between_flights(self) -> float:
        """Hours between landing and the return departure (local clock times)."""
        return (self.inbound.departure - self.outbound.arrival).total_seconds() / 3600

    @property
    def hours_at_destination(self) -> float:
        """Hours between flights minus the destination ground transfer."""
        transfer = self.destination_transfer.minutes if self.destination_transfer else 0
        return self.hours_between_flights - transfer / 60

    @property
    def price_per_24h(self) -> float:
        """Total price per 24 hours on the ground at the destination."""
        return self.price * 24 / max(self.hours_at_destination, 1.0)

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
            "transfer_cost": self.transfer_cost,
            "currency": self.currency,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "nights": self.nights,
            "days_away": self.days_away,
            "hours_between_flights": round(self.hours_between_flights, 1),
            "hours_at_destination": round(self.hours_at_destination, 1),
            "price_per_24h": round(self.price_per_24h, 2),
            "access": [
                {"airport": self.outbound.origin, **self.access[0].to_dict()},
                {"airport": self.inbound.destination, **self.access[1].to_dict()},
            ],
            "leave": self.leave.to_dict(),
            "outbound": self.outbound.to_dict(),
            "return": self.inbound.to_dict(),
            "destination_transfer": (
                self.destination_transfer.to_dict() if self.destination_transfer else None
            ),
            "home_transfer": self.home_transfer.to_dict() if self.home_transfer else None,
            "alternatives": [a.to_dict() for a in self.alternatives],
        }
