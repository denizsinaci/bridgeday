import csv
import io
import json
import re
from datetime import date

import pytest
from fakes import FakeProvider, load_fixture
from typer.testing import CliRunner

from bridgeday import cli, search
from bridgeday.providers.base import CachingProvider

runner = CliRunner()
# Typer forces colour when GITHUB_ACTIONS is set, so help text can contain
# ANSI styles and OSC 8 links; compare plain text.
_ANSI = re.compile(r"\x1b\[[0-9;]*m|\x1b\]8;[^\x1b]*\x1b\\")


def plain(text: str) -> str:
    return _ANSI.sub("", text)


ARGS = [
    "--from",
    "NUE,MUC",
    "--to",
    "ES",
    "--start",
    "2027-01-18",
    "--end",
    "2027-01-31",
    "--leave",
    "2",
    "--country-holidays",
    "DE",
    "--state",
    "BY",
]


@pytest.fixture(autouse=True)
def fake_world(monkeypatch):
    provider = FakeProvider(load_fixture("spain_jan2027.json"))
    monkeypatch.setattr(cli, "_make_provider", lambda config, use_cache: CachingProvider(provider))
    monkeypatch.setattr(search, "today", lambda: date(2026, 12, 1))
    return provider


def test_help_and_version():
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    text = plain(result.stdout)
    for flag in ("--leave", "--home-radius", "--home-access", "--work-end", "--dest-ground-km"):
        assert flag in text
    assert "--depart-after" not in text and "--max-ground-km" not in text  # hidden
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0 and "bridgeday" in plain(result.stdout)


@pytest.mark.parametrize(
    ("flag", "hint"),
    [("--depart-after", "--work-end"), ("--max-ground-km", "--dest-ground-km")],
)
def test_removed_flags_point_to_replacements(flag, hint):
    result = runner.invoke(cli.app, [*ARGS, flag, "100"])
    assert result.exit_code == 2
    assert hint in plain(result.output)


def test_compact_table_fits_120_columns():
    result = runner.invoke(cli.app, [*ARGS, "--top", "5"], env={"COLUMNS": "120"})
    assert result.exit_code == 0, result.output
    lines = plain(result.stdout).splitlines()
    header = next(line for line in lines if "Price" in line)
    for column in ("When", "There", "Leave", "Route"):
        assert column in header
    assert "Access" not in header and "Outbound" not in header
    rows = [line for line in lines if re.match(r"^\s*\d+\s+€", line)]
    assert len(rows) == 5  # one line per trip, nothing wrapped
    assert all(len(row) <= 120 and " | " in row and row.count("→") >= 2 for row in rows)
    assert "--wide shows flights" in plain(result.stdout)


@pytest.mark.parametrize("columns", [70, 80])
def test_narrow_terminals_put_the_route_on_its_own_line(columns):
    result = runner.invoke(cli.app, [*ARGS, "--top", "5"], env={"COLUMNS": str(columns)})
    assert result.exit_code == 0, result.output
    lines = plain(result.stdout).splitlines()
    head = lines.index(next(line for line in lines if line.lstrip().startswith("#  Price")))
    table = lines[head : head + 2 + 2 * 5]
    assert "Route" not in table[0]
    rows, routes = table[2::2], table[3::2]
    assert all(re.match(r"^\s*\d+\s+€\d+\s+\w{3} \d+ \w{3} → .* h\s+\d+$", r) for r in rows)
    assert all(r.startswith("   ") and " | " in r for r in routes)
    assert all(len(line) <= columns for line in table)


def test_leave_dates_only_in_wide():
    compact = plain(runner.invoke(cli.app, [*ARGS, "--top", "5"], env={"COLUMNS": "120"}).stdout)
    assert not re.search(r"\d \((Mon|Tue|Wed|Thu|Fri)", compact)
    wide = plain(
        runner.invoke(cli.app, [*ARGS, "--top", "5", "--wide"], env={"COLUMNS": "220"}).stdout
    )
    assert re.search(r"(Mon|Tue|Wed|Thu|Fri) \d+", wide)


def test_header_comes_before_the_search_line():
    result = runner.invoke(cli.app, [*ARGS, "--top", "3"], env={"COLUMNS": "120"})
    out = plain(result.output)
    assert out.index("bridgeday v") < out.index("Searching") < out.index("Price")


def test_access_and_hours_columns():
    wide = {"COLUMNS": "220"}
    result = runner.invoke(cli.app, [*ARGS, "--top", "3", "--wide"], env=wide)
    out = plain(result.stdout)
    assert "Access" in out and "There" in out and "/24 h" in out and "Outbound" in out
    assert "(~ = estimated from distance to NUE): NUE ~€0/~20 min, MUC ~€27/~2h35" in out
    result = runner.invoke(
        cli.app, [*ARGS, "--top", "3", "--wide", "--home-access", "NUE=5:30,MUC=15:60"], env=wide
    )
    assert result.exit_code == 0, result.output
    out = plain(result.stdout)
    assert "Home access, each way: NUE €5/30 min, MUC €15/1h00" in out
    assert "~" not in out.split("Home access")[1].splitlines()[0]


def test_table_output():
    result = runner.invoke(cli.app, [*ARGS, "--top", "3"])
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Best with 0 leave days" in out
    assert "Best value" in out
    assert "Not affiliated with Google" in out


def test_json_output():
    result = runner.invoke(cli.app, [*ARGS, "--format", "json", "--top", "4"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert len(data["results"]) == 4
    first = data["results"][0]
    assert {"price", "leave", "outbound", "return", "nights"} <= set(first)
    assert first["leave"]["total"] <= 2
    assert data["query"]["holiday_state"] == "BY"
    assert data["stats"]["calendar_queries"] > 0


def test_csv_output():
    result = runner.invoke(cli.app, [*ARGS, "--format", "csv", "--top", "3"])
    assert result.exit_code == 0, result.output
    rows = list(csv.DictReader(io.StringIO(result.stdout)))
    assert len(rows) == 3
    assert [int(r["rank"]) for r in rows] == [1, 2, 3]
    assert float(rows[0]["price"]) <= float(rows[1]["price"])


def test_sort_by_leave():
    result = runner.invoke(cli.app, [*ARGS, "--format", "json", "--sort", "leave"])
    leave = [r["leave"]["total"] for r in json.loads(result.stdout)["results"]]
    assert leave == sorted(leave)


def test_dry_run_makes_no_requests(fake_world):
    result = runner.invoke(cli.app, [*ARGS, "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Search plan" in result.stdout and "Phase 1 requests" in result.stdout
    assert fake_world.calls == []


def test_config_file(tmp_path):
    path = tmp_path / "trip.toml"
    path.write_text(
        'from = "NUE"\nto = ["PMI", "AGP"]\nleave = 1\nstart = "2027-01-18"\nend = "2027-01-31"\n',
        encoding="utf-8",
    )
    result = runner.invoke(cli.app, ["--config", str(path), "--format", "json"])
    assert result.exit_code in (0, 1), result.output
    data = json.loads(result.stdout)
    assert data["plan"]["destination_airports"] == ["PMI", "AGP"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--to", "ES", "--leave", "1", "--months", "2027-01"], "--from is required"),
        (
            ["--from", "NUE", "--to", "ES", "--leave", "1", "--months", "2027-01", "--state", "ZZ"],
            "Unknown subdivision",
        ),
        (
            ["--from", "QQQ", "--to", "ES", "--leave", "1", "--months", "2027-01"],
            "Unknown home airport",
        ),
    ],
)
def test_errors_exit_2(args, message):
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 2
    assert message in result.output


def test_no_results_exit_1():
    result = runner.invoke(
        cli.app,
        [
            "--from",
            "NUE",
            "--to",
            "PT",
            "--leave",
            "0",
            "--start",
            "2027-01-18",
            "--end",
            "2027-01-31",
        ],
    )
    assert result.exit_code == 1
    assert "No trips found" in result.stdout
