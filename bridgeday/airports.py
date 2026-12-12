"""Airport data: OurAirports loading, country/radius lookups and ground groups.

A trimmed copy of OurAirports (public domain, https://ourairports.com/data/)
ships with the package: every airport with an IATA code and scheduled
service. ``bridgeday --update-airports`` downloads a fresh copy into the
user cache directory, which then takes precedence over the bundled one.
"""

from __future__ import annotations

import csv
import io
import math
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from importlib import resources
from pathlib import Path

from bridgeday.models import road_km_estimate

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

OURAIRPORTS_URL = "https://davidmegginson.github.io/ourairports-data/airports.csv"
TRIMMED_FIELDS = ("iata", "name", "city", "country", "region", "lat", "lon", "type")
KEPT_TYPES = {"large_airport": "large", "medium_airport": "medium", "small_airport": "small"}
#: Airport types considered when expanding a country or a radius into airports.
COMMERCIAL_TYPES = frozenset({"large", "medium"})


@dataclass(frozen=True, slots=True)
class Airport:
    iata: str
    name: str
    city: str
    country: str  # ISO 3166-1 alpha-2
    region: str  # ISO 3166-2, e.g. "ES-IB"
    lat: float
    lon: float
    type: str  # large | medium | small

    @property
    def is_commercial(self) -> bool:
        return self.type in COMMERCIAL_TYPES

    @property
    def label(self) -> str:
        return f"{self.iata} ({self.city or self.name})"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def trim_ourairports(raw_csv: str) -> list[dict[str, str]]:
    """Reduce the full OurAirports CSV to scheduled airports with an IATA code."""
    rows: list[dict[str, str]] = []
    for row in csv.DictReader(io.StringIO(raw_csv)):
        iata = (row.get("iata_code") or "").strip().upper()
        kind = KEPT_TYPES.get(row.get("type", ""))
        if not iata or len(iata) != 3 or kind is None or row.get("scheduled_service") != "yes":
            continue
        rows.append(
            {
                "iata": iata,
                "name": row.get("name", "").strip(),
                "city": row.get("municipality", "").strip(),
                "country": row.get("iso_country", "").strip().upper(),
                "region": row.get("iso_region", "").strip().upper(),
                "lat": f"{float(row['latitude_deg']):.5f}",
                "lon": f"{float(row['longitude_deg']):.5f}",
                "type": kind,
            }
        )
    rows.sort(key=lambda r: r["iata"])
    return rows


def write_trimmed(rows: Iterable[dict[str, str]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=TRIMMED_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def download_airports(dest: Path, url: str = OURAIRPORTS_URL, timeout: float = 60.0) -> int:
    """Download OurAirports, trim it and store it at ``dest``. Returns the row count."""
    import urllib.request

    with urllib.request.urlopen(url, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    rows = trim_ourairports(raw)
    if len(rows) < 1000:  # sanity check against an error page
        raise RuntimeError(f"Downloaded airport list looks wrong ({len(rows)} rows)")
    write_trimmed(rows, dest)
    return len(rows)


def cached_airports_path() -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("bridgeday")) / "airports.csv"


def _read_bundled(name: str) -> str:
    return resources.files("bridgeday.data").joinpath(name).read_text(encoding="utf-8")


class GroundGroups:
    """Which airports share a landmass (see ``data/ground_groups.toml``)."""

    def __init__(self, airports: dict[str, str], landmasses: dict[str, list[str]]):
        self.airports = {k.upper(): v for k, v in airports.items()}
        self.country_landmass = {
            country.upper(): name for name, countries in landmasses.items() for country in countries
        }

    @classmethod
    def load(cls, text: str | None = None) -> GroundGroups:
        data = tomllib.loads(text if text is not None else _read_bundled("ground_groups.toml"))
        return cls(data.get("airports", {}), data.get("landmasses", {}))

    def group_of(self, iata: str, country: str) -> str:
        if iata in self.airports:
            return self.airports[iata]
        return self.country_landmass.get(country, f"mainland-{country}")


class AirportDB:
    """In-memory airport index with geographic helpers."""

    def __init__(self, airports: Iterable[Airport], groups: GroundGroups | None = None):
        self.by_iata: dict[str, Airport] = {a.iata: a for a in airports}
        self.groups = groups or GroundGroups.load()
        self._distance_cache: dict[tuple[str, str], float] = {}

    # -- loading -----------------------------------------------------------

    @classmethod
    def from_csv_text(cls, text: str, groups: GroundGroups | None = None) -> AirportDB:
        airports = [
            Airport(
                iata=row["iata"],
                name=row["name"],
                city=row["city"],
                country=row["country"],
                region=row["region"],
                lat=float(row["lat"]),
                lon=float(row["lon"]),
                type=row["type"],
            )
            for row in csv.DictReader(io.StringIO(text))
        ]
        return cls(airports, groups)

    @classmethod
    def load(cls, path: Path | None = None) -> AirportDB:
        """Load from ``path``, else the user cache copy, else the bundled copy."""
        if path is None:
            cached = cached_airports_path()
            path = cached if cached.exists() else None
        text = path.read_text(encoding="utf-8") if path else _read_bundled("airports.csv")
        return cls.from_csv_text(text)

    # -- lookups -----------------------------------------------------------

    def __contains__(self, iata: object) -> bool:
        return isinstance(iata, str) and iata.upper() in self.by_iata

    def __len__(self) -> int:
        return len(self.by_iata)

    def codes(self) -> list[str]:
        return sorted(self.by_iata)

    def get(self, iata: str) -> Airport:
        try:
            return self.by_iata[iata.upper()]
        except KeyError:
            raise KeyError(
                f"Unknown airport {iata!r} (not an airport with scheduled service in OurAirports)"
            ) from None

    @cached_property
    def countries(self) -> frozenset[str]:
        return frozenset(a.country for a in self.by_iata.values())

    def in_country(self, country: str, commercial_only: bool = True) -> list[Airport]:
        country = country.upper()
        found = [
            a
            for a in self.by_iata.values()
            if a.country == country and (a.is_commercial or not commercial_only)
        ]
        # Large airports first, then alphabetical: a stable, sensible order for chunking.
        return sorted(found, key=lambda a: (a.type != "large", a.iata))

    def distance_km(self, a: str, b: str) -> float:
        if a == b:
            return 0.0
        key = (a, b) if a < b else (b, a)
        if key not in self._distance_cache:
            x, y = self.get(a), self.get(b)
            self._distance_cache[key] = haversine_km(x.lat, x.lon, y.lat, y.lon)
        return self._distance_cache[key]

    def within_radius(self, center: str, radius_km: float) -> list[Airport]:
        """Commercial airports within ``radius_km`` of ``center`` (excluding it), nearest first."""
        c = self.get(center)
        found = [
            (haversine_km(c.lat, c.lon, a.lat, a.lon), a)
            for a in self.by_iata.values()
            if a.iata != c.iata and a.is_commercial
        ]
        return [a for d, a in sorted(found, key=lambda t: t[0]) if d <= radius_km]

    # -- ground connections ------------------------------------------------

    def ground_group(self, iata: str) -> str:
        airport = self.get(iata)
        return self.groups.group_of(airport.iata, airport.country)

    def road_km(self, a: str, b: str) -> int:
        """Estimated road distance (straight line × 1.3, rounded to 5 km), as shown in output."""
        return road_km_estimate(self.distance_km(a, b))

    def ground_connected(self, a: str, b: str, max_km: float) -> bool:
        """True if ``a`` and ``b`` share a landmass and the estimated road distance
        between them is at most ``max_km``."""
        if a == b:
            return True
        if a not in self or b not in self:
            return False
        return self.ground_group(a) == self.ground_group(b) and self.road_km(a, b) <= max_km

    def connected_sets(self, airports: Sequence[str], max_km: float) -> dict[str, frozenset[str]]:
        """For each airport, the airports in ``airports`` reachable from it by land."""
        return {
            a: frozenset(b for b in airports if self.ground_connected(a, b, max_km))
            for a in airports
        }
