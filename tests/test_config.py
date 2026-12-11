from datetime import date, time
from pathlib import Path

import pytest

from bridgeday.config import (
    ConfigError,
    build_config,
    parse_dates,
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
    assert cfg.min_nights == 1
    assert cfg.depart_after == time(17, 30)
    assert cfg.arrive_before == time(8, 30)
    assert cfg.max_ground_km == 300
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
        'depart-after = "16:00"\n'
        'extra-days-off = ["2027-02-15"]\n'
        "max_ground_km = 250\n",
        encoding="utf-8",
    )
    cfg = build_config({"leave": 3, "origins": None}, path)
    assert cfg.origins == ["NUE", "MUC"]
    assert cfg.leave == 3  # CLI wins
    assert cfg.max_nights == 7
    assert cfg.holiday_country == "DE" and cfg.holiday_state == "BY"
    assert cfg.depart_after == time(16, 0)
    assert cfg.extra_days_off == (date(2027, 2, 15),)
    assert cfg.max_ground_km == 250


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
