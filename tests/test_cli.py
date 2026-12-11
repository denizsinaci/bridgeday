import csv
import io
import json
from datetime import date

import pytest
from fakes import FakeProvider, load_fixture
from typer.testing import CliRunner

from bridgeday import cli, search
from bridgeday.providers.base import CachingProvider

runner = CliRunner()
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
    assert "--leave" in result.stdout and "--home-radius" in result.stdout
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0 and "bridgeday" in result.stdout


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
