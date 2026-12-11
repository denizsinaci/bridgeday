"""Flight provider backed by `fli <https://github.com/punitarani/fli>`_ (Google Flights).

How requests are made (fli 0.11):

* Single-airport and airport-list searches go through fli's public API
  (``SearchFlights`` with a ``FlightSearchFilters``). Google accepts up to 10
  airports per side in one search, so the engine can sweep a whole group of
  airports with one page fetch per day.
* Whole-country searches ("anywhere in Spain") use Google's country place IDs,
  which fli's public models cannot express. For those, this module encodes
  the search itself and uses fli's page transport (``fetch_payload``) and row
  decoder. That touches fli internals, so it is optional: if they move, the
  provider reports ``supports_country() == False`` and the engine falls back
  to airport-list searches through the public API.

Every request goes through a shared :class:`RateLimiter` on top of fli's own
limiter, so the tool stays far below Google's request ceiling.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from bridgeday.models import Leg, Segment
from bridgeday.providers.base import BaseProvider, Endpoint, ProviderError, RateLimiter

log = logging.getLogger(__name__)

try:  # fli's public API
    from fli.models import (
        Airport as FliAirport,
    )
    from fli.models import (
        FlightSearchFilters,
        FlightSegment,
        MaxStops,
        PassengerInfo,
        SortBy,
        TripType,
    )
    from fli.search import SearchFlights
except ImportError as exc:  # pragma: no cover - flights is a hard dependency
    raise ImportError("bridgeday needs the 'flights' package (pip install flights)") from exc

try:  # fli internals, only needed for whole-country searches
    from fli.search._decoders import parse_flight_row
    from fli.search._proto import encode_tfs_payload, passenger_codes
    from fli.search._tfs import fetch_payload, page_url
    from fli.search.client import get_client

    HAVE_PAGE_TRANSPORT = True
except ImportError:  # pragma: no cover - depends on the installed fli version
    HAVE_PAGE_TRANSPORT = False

try:
    from fli.search.exceptions import SearchParseError
except ImportError:  # pragma: no cover
    SearchParseError = RuntimeError  # type: ignore[assignment,misc]


#: Google knowledge-graph IDs of countries, usable as a search destination.
#: Each one was checked against the live site (it returns flights to airports
#: in that country). Countries missing here are searched airport by airport.
COUNTRY_PLACE_IDS: dict[str, str] = {
    "AL": "/m/0jdx",
    "AT": "/m/0h7x",
    "BE": "/m/0154j",
    "BG": "/m/015qh",
    "CH": "/m/06mzp",
    "CY": "/m/01ppq",
    "CZ": "/m/01mjq",
    "DE": "/m/0345h",
    "EG": "/m/02k54",
    "ES": "/m/06mkj",
    "FI": "/m/02vzc",
    "FR": "/m/0f8l9c",
    "GB": "/m/07ssc",
    "GR": "/m/035qy",
    "HR": "/m/01pj7",
    "HU": "/m/03gj2",
    "IE": "/m/03rt9",
    "IS": "/m/03rj0",
    "IT": "/m/03rjj",
    "MA": "/m/04wgh",
    "ME": "/m/056vv",
    "MT": "/m/04v3q",
    "NL": "/m/059j2",
    "NO": "/m/05b4w",
    "PL": "/m/05qhw",
    "PT": "/m/05r4w",
    "RO": "/m/06c1y",
    "SE": "/m/0d0vqn",
    "TN": "/m/07fj_",
    "TR": "/m/01znc_",
    "US": "/m/09c7w0",
}

# Location types inside Google's ``tfs`` search descriptor.
_PLACE_AIRPORT = 1
_PLACE_REGION = 3

_MAX_STOPS = {0: MaxStops.NON_STOP, 1: MaxStops.ONE_STOP_OR_FEWER, 2: MaxStops.TWO_OR_FEWER_STOPS}


# -- minimal protobuf helpers for the tfs descriptor -------------------------


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte, value = value & 0x7F, value >> 7
        out.append(byte | 0x80 if value else byte)
        if not value:
            return bytes(out)


def _field_bytes(field: int, payload: bytes) -> bytes:
    return _varint(field << 3 | 2) + _varint(len(payload)) + payload


def _field_varint(field: int, value: int) -> bytes:
    return _varint(field << 3) + _varint(value)


def _place(field: int, kind: int, code: str) -> bytes:
    return _field_bytes(field, _field_varint(1, kind) + _field_bytes(2, code.encode()))


def encode_one_way_segment(
    origins: list[tuple[int, str]], dests: list[tuple[int, str]], day: date, max_stops: int | None
) -> bytes:
    """Encode one search segment (field 3 of the tfs message).

    Mirrors fli's ``encode_tfs_segment`` but allows non-airport place types.
    """
    body = _field_bytes(2, day.isoformat().encode())
    if max_stops is not None:
        body += _field_varint(5, max_stops)
    for kind, code in origins:
        body += _place(13, kind, code)
    for kind, code in dests:
        body += _place(14, kind, code)
    return _field_bytes(3, body)


# -- conversion ---------------------------------------------------------------


def _code(enum_value: Any) -> str:
    name = getattr(enum_value, "name", None)
    return (name or str(enum_value)).removeprefix("_")


def _display(enum_value: Any) -> str:
    value = getattr(enum_value, "value", None)
    return str(value) if isinstance(value, str) else _code(enum_value)


def _fli_airport(code: str) -> Any | None:
    for name in (code, f"_{code}"):
        try:
            return FliAirport[name]
        except KeyError:
            continue
    return None


class FliProvider(BaseProvider):
    """Google Flights via fli."""

    name = "fli"
    max_airports_per_side = 10

    def __init__(
        self,
        currency: str = "EUR",
        adults: int = 1,
        max_stops: int = 1,
        min_interval: float = 0.35,
    ):
        self.currency = currency.upper()
        self.adults = adults
        self.max_stops = max_stops
        self.limiter = RateLimiter(min_interval)
        self._link_builder = SearchFlights()  # only used to build booking links (no network)

    @property
    def cache_namespace(self) -> str:
        return f"fli1|{self.currency}|a{self.adults}|s{self.max_stops}"

    def supports_country(self, country: str) -> bool:
        return HAVE_PAGE_TRANSPORT and country.upper() in COUNTRY_PLACE_IDS

    # -- searching ------------------------------------------------------------

    def flights(self, origin: Endpoint, dest: Endpoint, day: date) -> list[Leg]:
        use_page = bool(origin.country or dest.country)
        if not use_page:
            fli_origins = [_fli_airport(c) for c in origin.airports]
            fli_dests = [_fli_airport(c) for c in dest.airports]
            if None in fli_origins or None in fli_dests:
                if HAVE_PAGE_TRANSPORT:
                    use_page = True  # codes unknown to fli's enum: encode them ourselves
                else:
                    fli_origins = [a for a in fli_origins if a is not None]
                    fli_dests = [a for a in fli_dests if a is not None]
                    if not fli_origins or not fli_dests:
                        return []
        self.limiter.wait()
        rows = (
            self._page_search(origin, dest, day)
            if use_page
            else self._public_search(fli_origins, fli_dests, day)
        )
        legs = []
        for row in rows:
            leg = self._to_leg(row)
            if leg is not None:
                legs.append(leg)
        return legs

    def _public_search(self, origins: list[Any], dests: list[Any], day: date) -> list[Any]:
        filters = FlightSearchFilters(
            trip_type=TripType.ONE_WAY,
            passenger_info=PassengerInfo(adults=self.adults),
            flight_segments=[
                FlightSegment(
                    departure_airport=[[a, 0] for a in origins],
                    arrival_airport=[[a, 0] for a in dests],
                    travel_date=day.isoformat(),
                )
            ],
            stops=_MAX_STOPS.get(self.max_stops, MaxStops.ANY),
            sort_by=SortBy.CHEAPEST,
        )
        try:
            result = SearchFlights().search(filters, currency=self.currency)
        except SearchParseError as exc:
            raise ProviderError(str(exc), throttled=True) from exc
        except Exception as exc:
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        return [r for r in (result or []) if not isinstance(r, tuple)]

    def _page_search(self, origin: Endpoint, dest: Endpoint, day: date) -> list[Any]:
        if not HAVE_PAGE_TRANSPORT:  # pragma: no cover
            raise ProviderError("country search needs fli's page transport")

        def places(endpoint: Endpoint) -> list[tuple[int, str]]:
            if endpoint.country:
                return [(_PLACE_REGION, COUNTRY_PLACE_IDS[endpoint.country])]
            return [(_PLACE_AIRPORT, code) for code in endpoint.airports]

        segment = encode_one_way_segment(places(origin), places(dest), day, self.max_stops)
        tfs = encode_tfs_payload(
            segment,
            is_one_way=True,
            passengers=passenger_codes(PassengerInfo(adults=self.adults)),
            seat=1,
        )
        try:
            payload = fetch_payload(get_client(), page_url(tfs, self.currency))
        except Exception as exc:
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        if payload is None:
            raise ProviderError("Google returned no results page (throttled?)", throttled=True)
        rows: list[Any] = []
        for index in (2, 3):
            block = payload[index] if isinstance(payload, list) and index < len(payload) else None
            if not isinstance(block, list) or not block or not isinstance(block[0], list):
                continue
            for raw in block[0]:
                try:
                    rows.append(parse_flight_row(raw))
                except (AttributeError, IndexError, KeyError, TypeError, ValueError):
                    continue  # adverts, half-populated rows, unknown airports
        return rows

    def _to_leg(self, result: Any) -> Leg | None:
        if getattr(result, "price", None) is None or not result.legs:
            return None
        segments = tuple(
            Segment(
                airline=_code(leg.airline),
                airline_name=_display(leg.airline),
                flight_number=str(leg.flight_number),
                origin=_code(leg.departure_airport),
                destination=_code(leg.arrival_airport),
                departure=leg.departure_datetime.replace(tzinfo=None),
                arrival=leg.arrival_datetime.replace(tzinfo=None),
            )
            for leg in result.legs
        )
        try:
            booking_url = self._link_builder.build_flight_booking_url(
                result, currency=self.currency
            )
        except Exception:  # pragma: no cover - URL is a nice-to-have
            booking_url = None
        return Leg(
            origin=segments[0].origin,
            destination=segments[-1].destination,
            departure=segments[0].departure,
            arrival=segments[-1].arrival,
            price=float(result.price),
            currency=(result.currency or self.currency).upper(),
            stops=int(result.stops),
            duration_min=int(result.duration),
            segments=segments,
            airline=result.primary_airline_name or segments[0].airline_name,
            booking_url=booking_url,
        )
