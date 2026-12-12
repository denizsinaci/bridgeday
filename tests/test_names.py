"""Readable airport and country names, and the autocomplete search over them."""

import pytest

from bridgeday.airports import Airport, AirportDB
from bridgeday.names import Names, auto_city, auto_name, curated_airports, fold
from bridgeday.providers.fli_provider import COUNTRY_PLACE_IDS


@pytest.fixture(scope="module")
def names() -> Names:
    return Names(AirportDB.load())


def test_curated_names_use_the_city_people_know(names):
    assert names.full("BGY") == "Milan – Bergamo (BGY)"
    assert names.full("GRO") == "Barcelona – Girona (GRO)"
    assert names.full("SAW") == "Istanbul – Sabiha Gökçen (SAW)"
    assert names.short("BGY") == "Milan (BGY)"
    # No separate airport name when it would only repeat the city.
    assert names.full("IST") == "Istanbul (IST)"


def test_city_names_are_localized_where_curated(names):
    assert names.full("MUC", "de") == "München – Franz Josef Strauss (MUC)"
    assert names.full("MUC", "tr") == "Münih – Franz Josef Strauss (MUC)"
    assert names.short("SAW", "tr") == "İstanbul (SAW)"
    assert names.city("FCO", "de") == "Rom"
    assert names.city("FCO", "tr") == "Roma"
    # Without a translation, the English city.
    assert names.city("GRO", "de") == "Barcelona"


def test_fallback_to_cleaned_ourairports_data():
    airports = [
        Airport(
            "XAA",
            "Orio al Serio International Airport",
            "Orio al Serio (BG)",
            "IT",
            "IT-25",
            45.67,
            9.70,
            "large",
        ),
        Airport("XAB", "Nuremberg Airport", "Nuremberg", "DE", "DE-BY", 49.5, 11.1, "large"),
        Airport(
            "XAC",
            "London Luton Airport",
            "London, Bedfordshire",
            "GB",
            "GB-ENG",
            51.9,
            -0.4,
            "large",
        ),
    ]
    names = Names(AirportDB(airports), curated={}, countries={"IT": {"en": "Italy"}})
    assert names.full("XAA") == "Orio al Serio (XAA)"
    assert names.full("XAB") == "Nuremberg (XAB)"
    assert names.full("XAC") == "London – Luton (XAC)"
    assert names.full("ZZZ") == "ZZZ (ZZZ)"  # unknown: nothing better to show
    assert names.country("IT", "de") == "Italy"  # falls back to English
    assert names.country("XX") == "XX"


@pytest.mark.parametrize(
    ("official", "city", "municipality", "expected"),
    [
        ("Milan Bergamo Airport", "Milan", "", "Bergamo"),
        ("Nuremberg Airport", "Nuremberg", "", ""),
        ("Lisbon Humberto Delgado Airport", "Lisbon", "", "Humberto Delgado"),
        ("Chelyabinsk Balandino Airport", "Chelyabinsk", "", "Balandino"),
        ("Kurchatov Chelyabinsk International Airport", "Chelyabinsk", "", "Kurchatov"),
        ("Bremen Airport", "Bremen", "", ""),
        # Only whole words are stripped: "Bergen" is not a prefix of "Bergenfield".
        ("Bergenfield Airfield", "Bergen", "", "Bergenfield"),
    ],
)
def test_auto_name(official, city, municipality, expected):
    assert auto_name(official, city, municipality) == expected


def test_auto_city():
    assert auto_city("London, Essex") == "London"
    assert auto_city("Helsinki (Vantaa)") == "Helsinki"
    assert auto_city("Orio al Serio (BG)") == "Orio al Serio"


def test_countries_by_name(names):
    assert names.country("ES") == "Spain"
    assert names.country("ES", "de") == "Spanien"
    assert names.country("ES", "tr") == "İspanya"
    assert names.country("TR") == "Türkiye"
    assert names.place("ES", "de") == "Spanien"
    assert names.place("BGY") == "Milan – Bergamo (BGY)"


def test_fold_ignores_case_accents_and_turkish_i():
    assert fold("München") == fold("MUNCHEN") == "munchen"
    assert fold("İstanbul") == fold("ISTANBUL") == "istanbul"
    assert fold("Iğdır") == "igdir"
    assert fold("Göteborg Landvetter") == "goteborg landvetter"
    assert fold("Tromsø") == "tromso"
    assert fold("Łódź") == "lodz"


@pytest.mark.parametrize(
    ("query", "lang", "expected"),
    [
        ("münchen", "de", "MUC"),
        ("munich", "en", "MUC"),
        ("MÜNCHEN", "en", "MUC"),
        ("münih", "tr", "MUC"),
        ("sabiha", "en", "SAW"),
        ("bergamo", "en", "BGY"),
        ("mailand", "de", "BGY"),
        ("MUC", "en", "MUC"),
        ("muc", "en", "MUC"),
    ],
)
def test_autocomplete_finds_airports(names, query, lang, expected):
    codes = [m.code for m in names.search(query, lang)]
    assert expected in codes, codes


def test_autocomplete_istanbul_has_both_airports(names):
    codes = [m.code for m in names.search("istanbul", "tr")]
    assert {"IST", "SAW"} <= set(codes[:3])
    assert [m.label for m in names.search("istanbul", "tr")][:2] == [
        "İstanbul (IST)",
        "İstanbul – Sabiha Gökçen (SAW)",
    ]


@pytest.mark.parametrize("query", ["ispanya", "spanien", "spain", "SPANIEN", "İspanya"])
def test_autocomplete_finds_countries_in_any_language(names, query):
    matches = names.search(query, "en", kinds=("country", "airport"))
    assert matches[0].kind == "country" and matches[0].code == "ES", matches[:3]
    # A country also brings up its main airports.
    assert any(m.kind == "airport" and names.country_of(m.code) == "ES" for m in matches)


def test_autocomplete_exact_code_first_and_labels_localized(names):
    first = names.search("bcn", "de")[0]
    assert first.code == "BCN" and first.label == "Barcelona – El Prat (BCN)"
    assert first.detail == "Spanien"
    assert names.search("", "en") == []
    assert names.search("   ", "en") == []


def test_airport_only_search_skips_countries(names):
    assert all(m.kind == "airport" for m in names.search("spanien", "de", kinds=("airport",)))


def test_curated_file_is_consistent(names):
    curated = curated_airports()
    assert len(curated) >= 1000
    for code, entry in curated.items():
        assert code in names.db, code
        assert entry["city"].strip() == entry["city"] and entry["city"], code
        assert set(entry) <= {"city", "name", "city_de", "city_tr"}, code


def test_every_fast_country_airport_is_curated(names):
    curated = curated_airports()
    missing = [
        a.iata for cc in COUNTRY_PLACE_IDS for a in names.db.in_country(cc) if a.iata not in curated
    ]
    assert missing == []
