from datetime import date, time
from pathlib import Path

import pytest

from bridgeday.config import (
    ConfigError,
    HomeAccess,
    build_config,
    parse_dates,
    parse_home_access,
    parse_months,
    parse_time,
    parse_workdays,
    split_list,
)

BASE = {"origins": "NUE", "destinations": "ES", "leave": 2, "months": "2027-01..2027-03"}


def test_parse_months():
    assert parse_months("2027-01..2027-03") == (date(2027, 1, 1), date(2027, 3, 31))
    assert parse_months("2028-02") == (date(2028, 2, 1), date(2028, 2, 29))
    with pytest.raises(ConfigError):
        parse_months("2027-03..2027-01")
    with pytest.raises(ConfigError):
        parse_months("2027-13")


def test_parse_time():
    assert parse_time("17:30") == time(17, 30)
    assert parse_time("8") == time(8, 0)
    assert parse_time("0830") == time(8, 30)
    with pytest.raises(ConfigError):
        parse_time("25:00")


def test_parse_workdays():
    assert parse_workdays("mon-fri") == frozenset(range(5))
    assert parse_workdays("Mon,Tue,Thu") == frozenset({0, 1, 3})
    assert parse_workdays("1-4") == frozenset(range(4))
    assert parse_workdays("fri-mon") == frozenset({4, 5, 6, 0})
    with pytest.raises(ConfigError):
        parse_workdays("funday")


def test_parse_dates_and_ranges():
    assert parse_dates("2027-02-15, 2027-03-01..2027-03-03") == [
        date(2027, 2, 15),
        date(2027, 3, 1),
        date(2027, 3, 2),
        date(2027, 3, 3),
    ]
    assert split_list(["a", " b ", ""]) == ["a", "b"]


def test_defaults_and_derived_values():
    cfg = build_config(BASE)
    assert cfg.origins == ["NUE"]
    assert cfg.destinations == ["ES"]
    assert (cfg.start, cfg.end) == (date(2027, 1, 1), date(2027, 3, 31))
    assert cfg.max_nights == 6  # leave + 4
    assert cfg.min_nights == 2
    assert cfg.work_end == time(17, 0)
    assert cfg.checkin_buffer_min == 90
    assert cfg.earliest_start == time(6, 0)
    assert cfg.arrive_before == time(8, 30)
    assert cfg.home_ground_km == 0
    assert cfg.dest_ground_km == 300
    assert cfg.home_access == {}
    assert cfg.min_hours == 0
    assert cfg.refine_airports == 5
    assert cfg.max_stops == 1
    assert cfg.top == 10 and cfg.candidates == 40 and cfg.workers == 4
    assert cfg.return_window_end == date(2027, 4, 6)


def test_mixed_destinations_and_codes_are_normalised():
    cfg = build_config({**BASE, "origins": "nue, muc", "destinations": "es,pt agp"})
    assert cfg.origins == ["NUE", "MUC"]
    assert cfg.destinations == ["ES", "PT", "AGP"]


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"origins": None}, "--from is required"),
        ({"leave": None}, "--leave is required"),
        ({"months": None}, "--start and --end"),
        ({"start": "2027-01-01"}, "either --months"),
        ({"origins": "NUERNBERG"}, "IATA"),
        ({"destinations": "SPAIN"}, "country code"),
        ({"leave": -1}, "leave"),
        ({"max_nights": 0}, "max_nights"),
        ({"min_nights": 5, "max_nights": 3}, "--max-nights"),
        ({"months": "2027-01..2027-12"}, "longer than"),
        ({"output_format": "xml"}, "output_format"),
        ({"top": 50}, "--candidates"),
    ],
)
def test_validation_errors(override, message):
    with pytest.raises(ConfigError, match=message):
        build_config({**BASE, **override})


def test_toml_file_and_cli_precedence(tmp_path: Path):
    path = tmp_path / "bridgeday.toml"
    path.write_text(
        'from = ["NUE", "MUC"]\n'
        'to = "ES"\n'
        "leave = 1\n"
        'months = "2027-02"\n'
        'country-holidays = "de"\n'
        'state = "by"\n'
        'work-end = "16:00"\n'
        'extra-days-off = ["2027-02-15"]\n'
        "dest_ground_km = 250\n"
        "home-ground-km = 120\n"
        "[home-access]\n"
        'FMM = "35:180"\n'
        "MUC = { cost = 15, minutes = 60 }\n",
        encoding="utf-8",
    )
    cfg = build_config({"leave": 3, "origins": None}, path)
    assert cfg.origins == ["NUE", "MUC"]
    assert cfg.leave == 3  # CLI wins
    assert cfg.max_nights == 7
    assert cfg.holiday_country == "DE" and cfg.holiday_state == "BY"
    assert cfg.work_end == time(16, 0)
    assert cfg.extra_days_off == (date(2027, 2, 15),)
    assert (cfg.dest_ground_km, cfg.home_ground_km) == (250, 120)
    assert cfg.home_access["FMM"] == HomeAccess(cost=35, minutes=180)
    assert cfg.home_access["MUC"] == HomeAccess(cost=15, minutes=60)


def test_home_access_parsing():
    assert parse_home_access("FMM=35:180, muc=15.5:60") == {
        "FMM": HomeAccess(cost=35, minutes=180),
        "MUC": HomeAccess(cost=15.5, minutes=60),
    }
    assert parse_home_access({"STR": [20, 90]}) == {"STR": HomeAccess(cost=20, minutes=90)}
    cfg = build_config({**BASE, "home_access": "FMM=35:180"})
    assert cfg.home_access["FMM"].minutes == 180
    assert not cfg.home_access["FMM"].estimated
    for bad, message in [
        ("FMM=35", "COST:MINUTES"),
        ("FMM35:180", "AIRPORT=COST:MINUTES"),
        ("FMMM=1:2", "IATA"),
        ("FMM=1:2000", "between 0 and 1440"),
    ]:
        with pytest.raises(ConfigError, match=message):
            parse_home_access(bad)
    with pytest.raises(ConfigError, match="unknown key"):
        parse_home_access({"FMM": {"cost": 1, "mins": 2}})
    with pytest.raises(ConfigError, match="negative"):
        parse_home_access({"FMM": [-1, 30]})


def test_min_nights_raises_default_max_nights():
    cfg = build_config({**BASE, "leave": 0, "min_nights": 5})
    assert (cfg.min_nights, cfg.max_nights) == (5, 5)


@pytest.mark.parametrize("key", ["depart-after", "max_ground_km"])
def test_replaced_toml_keys_explain_themselves(tmp_path: Path, key: str):
    path = tmp_path / "old.toml"
    path.write_text(f'{key} = "1"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="no longer supported"):
        build_config({}, path)


def test_toml_errors(tmp_path: Path):
    bad = tmp_path / "bad.toml"
    bad.write_text("from = \n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid TOML"):
        build_config({}, bad)
    unknown = tmp_path / "unknown.toml"
    unknown.write_text('colour = "blue"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="Unknown key"):
        build_config({}, unknown)
    with pytest.raises(ConfigError, match="not found"):
        build_config({}, tmp_path / "missing.toml")


def test_example_config_parses():
    example = Path(__file__).resolve().parent.parent / "bridgeday.example.toml"
    cfg = build_config({}, example)
    assert cfg.origins and cfg.destinations
