"""Readable airport and country names, localized, and search over them.

Airports are shown as "City – Airport (CODE)" ("Milan – Bergamo (BGY)") or,
where space is tight, "City (CODE)". Names come from the curated
``data/airport_names.toml`` and fall back to OurAirports' data, cleaned up by
:func:`auto_city` and :func:`auto_name`. Countries come from
``data/countries.toml``.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from bridgeday.airports import AirportDB

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

LANGS = ("en", "de", "tr")
DEFAULT_LANG = "en"

# Words that end an airport's official name and add nothing to it.
_SUFFIX = re.compile(
    r"\s*\b(?:International\s+|Intl\.?\s+|Regional\s+|Municipal\s+|National\s+)?"
    r"(?:Airport|Aerodrome|Airfield|Air Base|Airbase|Air Station|Airstrip|Airpark|Jetport)\b.*$",
    re.IGNORECASE,
)
_SEPARATORS = " -–—/,"
# Letters that Unicode decomposition does not reduce to ASCII.
_EXTRA_FOLDS = str.maketrans(
    {"ı": "i", "ø": "o", "æ": "ae", "œ": "oe", "ł": "l", "đ": "d", "ð": "d", "þ": "th", "ß": "ss"}
)


def fold(text: str) -> str:
    """Case- and accent-insensitive form for matching: ``"Münih"`` → ``"munih"``.

    Handles Turkish dotted and dotless i (``"İstanbul"``, ``"Iğdır"``) and
    letters such as ``ø``, ``ł`` and ``ß``.
    """
    lowered = text.replace("İ", "i").replace("I", "i").lower().translate(_EXTRA_FOLDS)
    decomposed = unicodedata.normalize("NFKD", lowered)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^0-9a-z]+", " ", plain).strip()


def auto_city(municipality: str) -> str:
    """OurAirports' municipality without regions or notes: ``"London, Essex"`` → ``"London"``."""
    city = re.sub(r"\s*\([^)]*\)", "", municipality)
    city = city.split(",")[0].split(" / ")[0]
    return city.strip()


def auto_name(name: str, city: str, municipality: str = "") -> str:
    """A short airport name: ``"Milan Bergamo Airport"`` (city Milan) → ``"Bergamo"``.

    Empty when the name only repeats the city (``"Nuremberg Airport"``).
    """
    short = _SUFFIX.sub("", name).strip(_SEPARATORS)
    prefixes = {city, auto_city(municipality), city.split(" ")[0], city.split("-")[0]}
    for prefix in sorted((p for p in prefixes if p), key=len, reverse=True):
        if fold(short) == fold(prefix):
            return ""
        if (
            short.lower().startswith(prefix.lower())
            and len(short) > len(prefix)
            and short[len(prefix)] in _SEPARATORS
        ):
            short = short[len(prefix) :].strip(_SEPARATORS)
            break
    for suffix in (city, auto_city(municipality)):
        if (
            suffix
            and short.lower().endswith(suffix.lower())
            and len(short) > len(suffix)
            and short[-len(suffix) - 1] in _SEPARATORS
        ):
            short = short[: -len(suffix)].strip(_SEPARATORS)
    return "" if fold(short) == fold(city) else short


def _toml(name: str) -> dict[str, Any]:
    text = resources.files("bridgeday.data").joinpath(name).read_text(encoding="utf-8")
    return tomllib.loads(text)


@cache
def curated_airports() -> dict[str, dict[str, str]]:
    return dict(_toml("airport_names.toml")["airports"])


@cache
def country_names() -> dict[str, dict[str, str]]:
    return dict(_toml("countries.toml")["countries"])


@dataclass(frozen=True)
class Match:
    """One autocomplete suggestion."""

    kind: str  # "airport" or "country"
    code: str
    label: str  # "Milan – Bergamo (BGY)" or "Spain"
    detail: str  # the country for an airport, "42 airports" data for a country
    score: int

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "code": self.code, "label": self.label, "detail": self.detail}


class Names:
    """Display names for one airport database, in English, German or Turkish."""

    def __init__(
        self,
        db: AirportDB,
        curated: dict[str, dict[str, str]] | None = None,
        countries: dict[str, dict[str, str]] | None = None,
    ):
        self.db = db
        self.curated = curated_airports() if curated is None else curated
        self.countries = country_names() if countries is None else countries
        self._index: list[tuple[str, str, tuple[str, ...]]] | None = None

    # -- airports --------------------------------------------------------------

    def city(self, code: str, lang: str = DEFAULT_LANG) -> str:
        entry = self.curated.get(code)
        if entry:
            return entry.get(f"city_{lang}") or entry["city"]
        if code in self.db:
            airport = self.db.get(code)
            return auto_city(airport.city) or auto_name(airport.name, "") or code
        return code

    def airport_name(self, code: str) -> str:
        """The short airport name, or "" when it would only repeat the city."""
        entry = self.curated.get(code)
        if entry is not None:
            return entry.get("name", "")
        if code in self.db:
            airport = self.db.get(code)
            return auto_name(airport.name, auto_city(airport.city), airport.city)
        return ""

    def full(self, code: str, lang: str = DEFAULT_LANG) -> str:
        """``Milan – Bergamo (BGY)``; ``Nuremberg (NUE)`` when there is no separate name."""
        city, name = self.city(code, lang), self.airport_name(code)
        return f"{city} – {name} ({code})" if name else f"{city} ({code})"

    def short(self, code: str, lang: str = DEFAULT_LANG) -> str:
        """``Milan (BGY)``, for tight spaces (with :meth:`full` on hover)."""
        return f"{self.city(code, lang)} ({code})"

    def country_of(self, code: str) -> str:
        return self.db.get(code).country if code in self.db else ""

    # -- countries -------------------------------------------------------------

    def country(self, cc: str, lang: str = DEFAULT_LANG) -> str:
        entry = self.countries.get(cc.upper())
        if not entry:
            return cc.upper()
        return entry.get(lang) or entry["en"]

    def place(self, code: str, lang: str = DEFAULT_LANG) -> str:
        """A ``--to``/``--from`` token: a country name or an airport's full name."""
        return self.country(code, lang) if len(code) == 2 else self.full(code, lang)

    # -- search ------------------------------------------------------------------

    def _build_index(self) -> list[tuple[str, str, tuple[str, ...]]]:
        """(kind, code, searchable texts) for every airport and country."""
        index: list[tuple[str, str, tuple[str, ...]]] = []
        for cc, names in self.countries.items():
            index.append(("country", cc, tuple(fold(n) for n in {cc, *names.values()})))
        for code in self.db.codes():
            airport = self.db.get(code)
            texts = {code, airport.name, airport.city, self.airport_name(code)}
            texts.update(self.city(code, lang) for lang in LANGS)
            index.append(("airport", code, tuple(fold(t) for t in texts if t)))
        return index

    def search(
        self,
        query: str,
        lang: str = DEFAULT_LANG,
        limit: int = 12,
        kinds: tuple[str, ...] = ("airport", "country"),
    ) -> list[Match]:
        """Airports and countries matching ``query`` by code, city, airport or country name.

        Matching ignores case and accents and works in all three languages:
        ``münchen``, ``munich`` and ``münih`` all find MUC; ``ispanya`` and
        ``spanien`` find Spain. A matching country also brings up its largest
        airports.
        """
        q = fold(query)
        if not q:
            return []
        if self._index is None:
            self._index = self._build_index()
        size_rank = {"large": 0, "medium": 1, "small": 2}
        matches: dict[tuple[str, str], Match] = {}

        def add(kind: str, code: str, score: int) -> None:
            key = (kind, code)
            if key in matches and matches[key].score <= score:
                return
            if kind == "country":
                label = self.country(code, lang)
                count = len(self.db.in_country(code))
                detail = str(count)
            else:
                label = self.full(code, lang)
                detail = self.country(self.country_of(code), lang)
            matches[key] = Match(kind, code, label, detail, score)

        matched_countries: list[tuple[int, str]] = []
        for kind, code, texts in self._index:
            if kind not in kinds and not (kind == "country" and "airport" in kinds):
                continue
            score = _score(q, code, texts)
            if score is None:
                continue
            if kind == "country":
                matched_countries.append((score, code))
                if "country" in kinds:
                    add(kind, code, score * 10 - 1)  # a country wins a tie with its airports
            else:
                airport = self.db.get(code)
                add(kind, code, score * 10 + size_rank.get(airport.type, 3))
        # "spanien" should also offer Spain's main airports.
        if "airport" in kinds and len(q) >= 3:
            for score, cc in sorted(matched_countries)[:2]:
                for airport in self.db.in_country(cc):
                    if airport.type == "large":
                        add("airport", airport.iata, 40 + score * 10)
        ranked = sorted(matches.values(), key=lambda m: (m.score, m.kind != "country", m.label))
        return ranked[:limit]


def _score(q: str, code: str, texts: tuple[str, ...]) -> int | None:
    """Lower is better: exact code, start of a name, start of a word, anywhere."""
    if q == fold(code):
        return 0
    best: int | None = None
    for text in texts:
        if text == q:
            score = 1
        elif text.startswith(q):
            score = 2
        elif f" {q}" in f" {text}":
            score = 3
        elif len(q) >= 4 and q in text:
            score = 4
        else:
            continue
        best = score if best is None else min(best, score)
    return best
