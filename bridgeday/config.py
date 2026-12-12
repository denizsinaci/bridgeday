"""Search configuration: parsing of CLI/TOML values and validation.

Precedence: built-in defaults < TOML config file < command-line flags.
TOML keys use the long flag names (``home-radius`` or ``home_radius``).
"""

from __future__ import annotations

import calendar as stdlib_calendar
import re
import sys
from datetime import date, time, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_core import PydanticCustomError

from bridgeday.calendar import DEFAULT_WORKDAYS, WEEKDAY_ABBR
from bridgeday.models import HomeAccess

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

#: Longest search window accepted, in days. Every date costs a page fetch per
#: direction, so very long windows mean a lot of requests.
MAX_WINDOW_DAYS = 186


class ConfigError(ValueError):
    """Invalid user input, with a message meant for the terminal.

    ``details`` lists the individual problems for callers that show them per
    field (the web UI): ``{"field", "type", "ctx", "message"}`` each, where
    ``type`` is pydantic's error type (``greater_than_equal``, ...) or one of
    bridgeday's own (``end_before_start``, ``window_too_long``, ...).
    """

    def __init__(self, message: str, details: list[dict[str, Any]] | None = None):
        super().__init__(message)
        self.details = details or []


# ---------------------------------------------------------------------------
# Small parsers (shared by the CLI and the TOML loader)
# ---------------------------------------------------------------------------


def split_list(value: Any) -> list[str]:
    """Accept ``"a,b"``, ``"a b"`` or ``["a", "b"]`` and return clean tokens."""
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else re.split(r"[,\s;]+", str(value))
    return [str(i).strip() for i in items if str(i).strip()]


def parse_codes(value: Any) -> list[str]:
    return [c.upper() for c in split_list(value)]


def parse_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ConfigError(f"Invalid date {value!r}; use YYYY-MM-DD") from None


def parse_month(value: str) -> tuple[date, date]:
    match = re.fullmatch(r"(\d{4})-(\d{1,2})", value.strip())
    if not match:
        raise ConfigError(f"Invalid month {value!r}; use YYYY-MM")
    year, month = int(match[1]), int(match[2])
    if not 1 <= month <= 12:
        raise ConfigError(f"Invalid month {value!r}")
    last = stdlib_calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def parse_months(value: str) -> tuple[date, date]:
    """``2027-01..2027-03`` → (2027-01-01, 2027-03-31); a single month also works."""
    parts = [p for p in re.split(r"\.\.|/", value.strip()) if p]
    if len(parts) == 1:
        return parse_month(parts[0])
    if len(parts) == 2:
        first, _ = parse_month(parts[0])
        _, last = parse_month(parts[1])
        if last < first:
            raise ConfigError(f"Month range {value!r} ends before it starts")
        return first, last
    raise ConfigError(f"Invalid month range {value!r}; use YYYY-MM..YYYY-MM")


def parse_time(value: Any) -> time:
    if isinstance(value, time):
        return value
    match = re.fullmatch(r"(\d{1,2})(?::?(\d{2}))?", str(value).strip())
    if not match or int(match[1]) > 23 or int(match[2] or 0) > 59:
        raise ConfigError(f"Invalid time {value!r}; use HH:MM")
    return time(int(match[1]), int(match[2] or 0))


_DAY_ALIASES = {name: i for i, name in enumerate(WEEKDAY_ABBR)}
_DAY_ALIASES.update({str(i + 1): i for i in range(7)})


def _day_index(token: str) -> int:
    key = token.strip().lower()[:3] if not token.strip().isdigit() else token.strip()
    if key not in _DAY_ALIASES:
        raise ConfigError(f"Invalid weekday {token!r}; use mon..sun or 1..7")
    return _DAY_ALIASES[key]


def parse_workdays(value: Any) -> frozenset[int]:
    """``mon-fri``, ``mon,tue,thu`` or ``1-5`` (1 = Monday)."""
    if value is None:
        return DEFAULT_WORKDAYS
    if isinstance(value, (set, frozenset)):
        return frozenset(int(v) for v in value)
    days: set[int] = set()
    for token in split_list(value):
        if "-" in token:
            a, b = (_day_index(t) for t in token.split("-", 1))
            span = range(a, b + 1) if a <= b else [*range(a, 7), *range(0, b + 1)]
            days.update(span)
        else:
            days.add(_day_index(token))
    if not days:
        raise ConfigError("At least one workday is required")
    return frozenset(days)


def parse_dates(value: Any) -> list[date]:
    """Comma-separated dates and ``start..end`` ranges."""
    out: list[date] = []
    for token in split_list(value):
        if ".." in token:
            a, b = (parse_date(t) for t in token.split("..", 1))
            if b < a:
                raise ConfigError(f"Date range {token!r} ends before it starts")
            out.extend(a + timedelta(days=i) for i in range((b - a).days + 1))
        else:
            out.append(parse_date(token))
    return sorted(set(out))


MAX_ACCESS_MINUTES = 1440


def _access_value(code: str, value: Any) -> HomeAccess:
    if isinstance(value, HomeAccess):
        return value
    if isinstance(value, dict):
        unknown = set(value) - {"cost", "minutes"}
        if unknown:
            raise ConfigError(
                f"Invalid home access for {code}: unknown key(s) {', '.join(sorted(unknown))}"
            )
        cost, minutes = value.get("cost", 0), value.get("minutes", 0)
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        cost, minutes = value
    else:
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*:\s*(\d+)\s*", str(value))
        if not match:
            raise ConfigError(
                f"Invalid home access {code}={value!r}; use COST:MINUTES, e.g. {code}=35:180"
            )
        cost, minutes = match[1], match[2]
    try:
        cost, minutes = float(cost), int(minutes)
    except (TypeError, ValueError):
        raise ConfigError(f"Invalid home access for {code}: {value!r}") from None
    if cost < 0:
        raise ConfigError(f"Invalid home access for {code}: the cost cannot be negative")
    if not 0 <= minutes <= MAX_ACCESS_MINUTES:
        raise ConfigError(
            f"Invalid home access for {code}: minutes must be between 0 and {MAX_ACCESS_MINUTES}"
        )
    return HomeAccess(cost=cost, minutes=minutes)


def parse_home_access(value: Any) -> dict[str, HomeAccess]:
    """``"FMM=35:180,MUC=15:60"`` or a TOML table → {airport: HomeAccess}.

    The cost is per direction (home → airport, or airport → home), in the
    search currency; minutes are door-to-airport travel time.
    """
    if value is None:
        return {}
    items: list[tuple[str, Any]]
    if isinstance(value, dict):
        items = [(str(k), v) for k, v in value.items()]
    else:
        items = []
        for token in split_list(value):
            if "=" not in token:
                raise ConfigError(f"Invalid home access {token!r}; use AIRPORT=COST:MINUTES")
            code, _, rest = token.partition("=")
            items.append((code, rest))
    out: dict[str, HomeAccess] = {}
    for code, raw in items:
        code = code.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{3}", code):
            raise ConfigError(f"{code!r} in --home-access is not an IATA airport code")
        out[code] = _access_value(code, raw)
    return out


# ---------------------------------------------------------------------------
# The validated configuration
# ---------------------------------------------------------------------------


class SearchConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    origins: list[str] = Field(min_length=1)
    home_radius_km: float = Field(default=0, ge=0, le=1000)
    destinations: list[str] = Field(min_length=1)
    start: date
    end: date
    leave: int = Field(ge=0, le=30)
    holiday_country: str | None = None
    holiday_state: str | None = None
    min_nights: int = Field(default=2, ge=1, le=30)
    max_nights: int = Field(ge=1, le=30)
    min_hours: float = Field(default=0, ge=0, le=720)
    work_end: time = time(17, 0)
    checkin_buffer_min: int = Field(default=90, ge=0, le=600)
    earliest_start: time = time(6, 0)
    arrive_before: time = time(8, 30)
    workdays: frozenset[int] = DEFAULT_WORKDAYS
    extra_days_off: tuple[date, ...] = ()
    home_access: dict[str, HomeAccess] = Field(default_factory=dict)
    home_ground_km: float = Field(default=0, ge=0, le=2000)
    dest_ground_km: float = Field(default=300, ge=0, le=2000)
    max_stops: int = Field(default=1, ge=0, le=2)
    currency: str = "EUR"
    adults: int = Field(default=1, ge=1, le=9)
    top: int = Field(default=10, ge=1, le=200)
    output_format: Literal["table", "json", "csv"] = "table"
    wide: bool = False
    #: HTML report: None = off, "" = write to the cache dir and open it, else a path.
    html: str | None = None
    #: Language of the HTML report; None = English, with the reader's last choice remembered.
    lang: Literal["en", "tr", "de"] | None = None
    sort: Literal["price", "value", "leave"] = "price"
    candidates: int = Field(default=40, ge=1, le=500)
    workers: int = Field(default=4, ge=1, le=8)
    cache_ttl_hours: float = Field(default=6, ge=0)
    use_cache: bool = True
    sweep: Literal["auto", "country", "airports"] = "auto"
    refine_airports: int = Field(default=5, ge=0, le=20)

    @field_validator("origins")
    @classmethod
    def _check_origins(cls, v: list[str]) -> list[str]:
        for code in v:
            if not re.fullmatch(r"[A-Z0-9]{3}", code):
                raise ValueError(f"{code!r} is not an IATA airport code")
        return list(dict.fromkeys(v))

    @field_validator("html", mode="before")
    @classmethod
    def _html_flag(cls, v: object) -> object:
        # TOML: html = true / false, or html = "report.html".
        if v is True:
            return ""
        if v is False:
            return None
        return v

    @field_validator("lang", mode="before")
    @classmethod
    def _lang_code(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("destinations")
    @classmethod
    def _check_destinations(cls, v: list[str]) -> list[str]:
        for code in v:
            if not re.fullmatch(r"[A-Z]{2}|[A-Z0-9]{3}", code):
                raise ValueError(
                    f"{code!r} is neither a 2-letter country code nor a 3-letter airport code"
                )
        return list(dict.fromkeys(v))

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, v: str) -> str:
        v = v.upper()
        if not re.fullmatch(r"[A-Z]{3}", v):
            raise ValueError(f"{v!r} is not an ISO 4217 currency code")
        return v

    @model_validator(mode="after")
    def _check_window(self) -> SearchConfig:
        if self.end < self.start:
            raise PydanticCustomError("end_before_start", "--end is before --start")
        if (self.end - self.start).days + 1 > MAX_WINDOW_DAYS:
            raise PydanticCustomError(
                "window_too_long",
                "The window is longer than {days} days; split the search into "
                "smaller windows (every date costs requests)",
                {"days": MAX_WINDOW_DAYS},
            )
        if self.max_nights < self.min_nights:
            raise PydanticCustomError("nights_order", "--max-nights is smaller than --min-nights")
        if self.candidates < self.top:
            raise PydanticCustomError("candidates_top", "--candidates must be at least --top")
        return self

    @property
    def return_window_end(self) -> date:
        return self.end + timedelta(days=self.max_nights)


# Keys accepted in TOML (and their CLI flag names), mapped to model fields.
_KEY_MAP = {
    "from": "origins",
    "origins": "origins",
    "home_radius": "home_radius_km",
    "to": "destinations",
    "destinations": "destinations",
    "start": "start",
    "end": "end",
    "months": "months",
    "leave": "leave",
    "country_holidays": "holiday_country",
    "state": "holiday_state",
    "min_nights": "min_nights",
    "max_nights": "max_nights",
    "min_hours": "min_hours",
    "work_end": "work_end",
    "checkin_buffer": "checkin_buffer_min",
    "earliest_start": "earliest_start",
    "arrive_before": "arrive_before",
    "workdays": "workdays",
    "extra_days_off": "extra_days_off",
    "home_access": "home_access",
    "home_ground_km": "home_ground_km",
    "dest_ground_km": "dest_ground_km",
    "max_stops": "max_stops",
    "currency": "currency",
    "adults": "adults",
    "top": "top",
    "format": "output_format",
    "wide": "wide",
    "html": "html",
    "lang": "lang",
    "sort": "sort",
    "candidates": "candidates",
    "workers": "workers",
    "cache_ttl": "cache_ttl_hours",
    "no_cache": "no_cache",
    "sweep": "sweep",
    "refine_airports": "refine_airports",
}

# Keys from bridgeday 1.0 that were replaced, with a hint for the user.
_REPLACED_KEYS = {
    "depart_after": "it was replaced by work-end (plus checkin-buffer and home-access)",
    "max_ground_km": "it was split into home-ground-km and dest-ground-km",
}


def load_toml(path: Path) -> dict[str, Any]:
    """Read a config file and map its keys onto :class:`SearchConfig` field names."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Config file not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Invalid TOML in {path}: {exc}") from None
    if isinstance(data.get("bridgeday"), dict):  # allow an optional [bridgeday] table
        data = data["bridgeday"]
    out: dict[str, Any] = {}
    for key, value in data.items():
        norm = key.replace("-", "_").lower()
        if norm in _REPLACED_KEYS:
            raise ConfigError(
                f"Key {key!r} in {path} is no longer supported: {_REPLACED_KEYS[norm]}"
            )
        if norm not in _KEY_MAP:
            raise ConfigError(f"Unknown key {key!r} in {path}")
        out[_KEY_MAP[norm]] = value
    return out


def build_config(cli: dict[str, Any], config_file: Path | None = None) -> SearchConfig:
    """Merge defaults, an optional TOML file and CLI values (``None`` = not given)."""
    raw: dict[str, Any] = load_toml(config_file) if config_file else {}
    for key, value in cli.items():
        if value is not None:
            raw[key] = value

    values: dict[str, Any] = {}
    try:
        if "origins" not in raw:
            raise ConfigError("--from is required (home airport, e.g. --from NUE)")
        if "destinations" not in raw:
            raise ConfigError("--to is required (country code like ES, or airports like AGP,ALC)")
        if "leave" not in raw:
            raise ConfigError("--leave is required (maximum leave days you are willing to take)")
        values["origins"] = parse_codes(raw.pop("origins"))
        values["destinations"] = parse_codes(raw.pop("destinations"))

        months = raw.pop("months", None)
        start, end = raw.pop("start", None), raw.pop("end", None)
        if months is not None:
            if start is not None or end is not None:
                raise ConfigError("Use either --months or --start/--end, not both")
            values["start"], values["end"] = parse_months(str(months))
        else:
            if start is None or end is None:
                raise ConfigError("Give the travel window with --start and --end, or --months")
            values["start"], values["end"] = parse_date(start), parse_date(end)

        values["leave"] = int(raw.pop("leave"))
        if "max_nights" in raw:
            values["max_nights"] = int(raw.pop("max_nights"))
        else:
            min_nights = int(raw.get("min_nights", SearchConfig.model_fields["min_nights"].default))
            values["max_nights"] = max(values["leave"] + 4, min_nights)
        for key in ("work_end", "earliest_start", "arrive_before"):
            if key in raw:
                values[key] = parse_time(raw.pop(key))
        if "home_access" in raw:
            values["home_access"] = parse_home_access(raw.pop("home_access"))
        if "workdays" in raw:
            values["workdays"] = parse_workdays(raw.pop("workdays"))
        if "extra_days_off" in raw:
            values["extra_days_off"] = tuple(parse_dates(raw.pop("extra_days_off")))
        for key in ("holiday_country", "holiday_state"):
            if raw.get(key) is not None:
                values[key] = str(raw.pop(key)).upper()
        if raw.pop("no_cache", False):
            values["use_cache"] = False
        values.update(raw)
        return SearchConfig(**values)
    except ValidationError as exc:
        messages = []
        details = []
        for err in exc.errors():
            loc = ".".join(str(p) for p in err["loc"])
            msg = err["msg"].removeprefix("Value error, ")
            messages.append(f"{loc}: {msg}" if loc else msg)
            ctx = {k: v for k, v in (err.get("ctx") or {}).items() if k != "error"}
            details.append({"field": loc, "type": err["type"], "ctx": ctx, "message": msg})
        raise ConfigError("; ".join(messages), details) from None
