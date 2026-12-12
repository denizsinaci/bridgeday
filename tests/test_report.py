import json
import re
from datetime import date
from html.parser import HTMLParser

import pytest
from fakes import FakeProvider, load_fixture
from typer.testing import CliRunner

from bridgeday import cli, report, search
from bridgeday.config import build_config
from bridgeday.i18n import LANGS
from bridgeday.providers.base import CachingProvider
from bridgeday.report import GOOGLE_FLIGHTS, render_html, timeline

runner = CliRunner()

ARGS = [
    "--from",
    "NUE,MUC",
    "--to",
    "ES",
    "--start",
    "2027-01-01",
    "--end",
    "2027-01-31",
    "--leave",
    "2",
    "--country-holidays",
    "DE",
    "--state",
    "BY",
]

VOID = {"meta", "br", "hr", "img", "input", "link", "source", "wbr"}
URL = re.compile(r"(?:https?:)?//[^\s\"'<>)]+")


@pytest.fixture(autouse=True)
def fake_world(monkeypatch):
    provider = FakeProvider(load_fixture("spain_jan2027.json"))
    monkeypatch.setattr(cli, "_make_provider", lambda config, use_cache: CachingProvider(provider))
    monkeypatch.setattr(search, "today", lambda: date(2026, 12, 1))


@pytest.fixture
def opened(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(report.webbrowser, "open", lambda url: calls.append(url))
    return calls


class Structure(HTMLParser):
    """Checks that every element is closed in order and collects tags and attributes."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.tags: list[tuple[str, dict[str, str | None]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> (open: {self.stack[-3:]})")
        else:
            self.stack.pop()


def parse(html: str) -> Structure:
    parser = Structure()
    parser.feed(html)
    parser.close()
    return parser


def payload_from_json(*extra: str) -> dict:
    result = runner.invoke(cli.app, [*ARGS, "--format", "json", *extra])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def with_links(payload: dict) -> dict:
    """Give every leg a Google Flights URL, as the real provider does."""
    for trip in payload["results"]:
        for i, key in enumerate(("outbound", "return")):
            trip[key]["booking_url"] = f"{GOOGLE_FLIGHTS}/booking?tfs=T{trip['start']}{i}"
    return payload


def test_report_is_valid_self_contained_html():
    payload = with_links(payload_from_json())
    html = render_html(payload)
    assert html.startswith("<!DOCTYPE html>")
    doc = parse(html)
    assert doc.errors == [] and doc.stack == []
    names = [tag for tag, _ in doc.tags]
    for tag in ("html", "head", "body", "title", "style", "script"):
        assert names.count(tag) == 1, tag
    for tag in ("main", "footer", "nav"):
        assert names.count(tag) == len(LANGS), tag  # one pane per language
    # Nothing is loaded from elsewhere: no stylesheets, scripts, images or frames.
    assert not any(tag in {"link", "img", "iframe"} for tag in names)
    assert not any("src" in attrs for _, attrs in doc.tags)
    assert "prefers-color-scheme: dark" in html


def pane(html: str, lang: str) -> str:
    """The part of the report in one language."""
    start = html.index(f'<div class="lang-pane" data-lang="{lang}"')
    end = html.find('<div class="lang-pane"', start + 1)
    return html[start : end if end > 0 else len(html)]


def test_every_trip_has_a_card_with_its_flights():
    payload = with_links(payload_from_json())
    trips = payload["results"]
    assert trips
    html = render_html(payload)
    cards = [attrs for tag, attrs in parse(pane(html, "en")).tags if attrs.get("class") == "trip"]
    assert len(cards) == len(trips)
    assert html.count('<article class="trip"') == len(trips) * len(LANGS)
    for rank, (trip, card) in enumerate(zip(trips, cards, strict=True), 1):
        assert card["data-rank"] == str(rank)
        assert float(card["data-price"]) == trip["price"]
        assert int(card["data-leave"]) == trip["leave"]["total"]
        assert trip["outbound"]["flights"] in html and trip["return"]["flights"] in html
        assert trip["outbound"]["booking_url"] in html and trip["return"]["booking_url"] in html


def test_only_google_flights_links():
    payload = with_links(payload_from_json())
    payload["results"][0]["outbound"]["booking_url"] = "https://evil.example/phish"
    html = render_html(payload)
    assert "evil.example" not in html
    urls = URL.findall(html)
    assert urls, "expected Google Flights links"
    assert all(u.startswith(GOOGLE_FLIGHTS) for u in urls), [
        u for u in urls if not u.startswith(GOOGLE_FLIGHTS)
    ]


def test_header_summary_and_disclaimer():
    payload = payload_from_json()
    html = render_html(payload)
    assert "Wed 6 Jan · Epiphany" in html  # weekday holiday chip (DE-BY)
    for n in range(payload["query"]["leave"] + 1):
        assert f"Best with {n} leave day" in html
    assert "Best value" in html
    assert payload["disclaimer"] in html
    assert "<td>Nuremberg – Albrecht Dürer (NUE)</td>" in html
    assert "<td>Munich – Franz Josef Strauss (MUC)</td>" in html


def test_timeline_colours_each_day():
    trip = {
        "outbound": {"departure": "2027-01-05T19:40"},
        "return": {"arrival": "2027-01-11T07:30"},
        "leave": {
            "total": 2,
            "leave_days": [
                {"date": "2027-01-07", "reason": "workday away"},
                {"date": "2027-01-08", "reason": "workday away"},
            ],
            "free_days": [
                {"date": "2027-01-06", "reason": "holiday: Epiphany"},
                {"date": "2027-01-09", "reason": "Saturday"},
                {"date": "2027-01-10", "reason": "Sunday"},
            ],
        },
    }
    html = timeline(trip)
    kinds = re.findall(r'<li class="day (\w+)', html)
    # Tue (evening flight), Wed holiday, Thu+Fri leave, weekend, Mon (back before work)
    assert kinds == ["free", "holiday", "leave", "leave", "weekend", "weekend", "free"]
    assert 'title="Wed 6 Jan · public holiday: Epiphany"' in html
    assert "you fly at 19:40 after work" in html and "lands 07:30" in html
    assert "2 leave days → 7 days away" in html


def test_html_path_writes_without_opening(tmp_path, opened):
    target = tmp_path / "out" / "report.html"
    result = runner.invoke(cli.app, [*ARGS, "--html", str(target)], env={"COLUMNS": "120"})
    assert result.exit_code == 0, result.output
    assert target.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert opened == []
    assert "Price" in result.stdout  # the terminal table is still printed


def test_bare_html_writes_to_the_cache_dir_and_opens(tmp_path, monkeypatch, opened):
    target = tmp_path / "reports" / "auto.html"
    monkeypatch.setattr(report, "default_report_path", lambda: target)
    result = runner.invoke(cli.app, [*ARGS, "--html", "--top", "3"], env={"COLUMNS": "120"})
    assert result.exit_code == 0, result.output
    assert target.exists()
    assert opened == [target.resolve().as_uri()]
    text = target.read_text(encoding="utf-8")
    assert len(re.findall(r'<article class="trip"', text)) == 3 * len(LANGS)


def test_html_in_config_files():
    base = {"origins": "NUE", "destinations": "ES", "leave": 1, "months": "2027-01"}
    assert build_config({**base, "html": True}).html == ""
    assert build_config({**base, "html": False}).html is None
    assert build_config({**base, "html": "trips.html"}).html == "trips.html"


def test_report_has_a_pane_per_language_and_opens_in_english():
    html = render_html(payload_from_json())
    for lang in LANGS:
        assert f'<div class="lang-pane" data-lang="{lang}" lang="{lang}"' in html
    opening = re.findall(r'<div class="lang-pane" data-lang="(\w+)"[^>]*>', html)
    visible = [m for m in re.findall(r'<div class="lang-pane"[^>]*>', html) if " hidden" not in m]
    assert opening == list(LANGS) and len(visible) == 1 and 'data-lang="en"' in visible[0]
    assert '<html lang="en" data-lang="en" data-explicit="0">' in html
    for code in ("EN", "TR", "DE"):
        assert f">{code}</button>" in html


def test_report_text_is_localized():
    html = render_html(payload_from_json(), lang="de")
    de, tr, en = pane(html, "de"), pane(html, "tr"), pane(html, "en")
    assert '<html lang="de" data-lang="de" data-explicit="1">' in html
    # Dates, money, holidays and labels in each language.
    assert "Mi., 6. Jan. · Heilige Drei Könige" in de
    assert "6 Oca Çar · Epiphany" in tr  # no Turkish names for German holidays
    assert "Wed 6 Jan · Epiphany" in en
    assert "0 Urlaubstage: günstigste Reise" in de and "0 izin günü: en ucuz seyahat" in tr
    assert "38 €" in de and "€38" in en
    assert "Spanien (42 Flughäfen)" in de and "İspanya (42 havalimanı)" in tr
    assert "Nicht mit Google verbunden." in de and "Google ile bağlantılı değildir." in tr
    assert "Not affiliated with Google." in en


def test_report_names_airports_and_countries():
    payload = with_links(payload_from_json())
    html = render_html(payload)
    en = pane(html, "en")
    assert "Getaways from Nuremberg, Munich to Spain" in en
    # Full names where there is room, "City (CODE)" with the full name on hover.
    assert "Nuremberg – Albrecht Dürer (NUE)" in en
    assert '<span class="place" title="Barcelona – El Prat (BCN)">Barcelona (BCN)</span>' in en
    assert '<span class="place" title="Nürnberg – Albrecht Dürer (NUE)">Nürnberg (NUE)</span>' in (
        pane(html, "de")
    )
    # No bare airport code shown as text between tags.
    visible = re.sub(r"<[^>]+>", "|", en)
    for code in ("NUE", "MUC", "BCN", "ALC"):
        assert f"|{code}|" not in visible and f"| {code} |" not in visible


def test_cli_lang_option(tmp_path, opened):
    target = tmp_path / "rapor.html"
    result = runner.invoke(cli.app, [*ARGS, "--html", str(target), "--lang", "tr"])
    assert result.exit_code == 0, result.output
    assert '<html lang="tr" data-lang="tr" data-explicit="1">' in target.read_text(encoding="utf-8")
    result = runner.invoke(cli.app, [*ARGS, "--html", str(target), "--lang", "fr"])
    assert result.exit_code == 2 and "Input should be 'en', 'tr' or 'de'" in result.output
    toml = tmp_path / "bridgeday.toml"
    # A literal TOML string, so the backslashes of a Windows path are not escapes.
    toml.write_text(f"lang = \"DE\"\nhtml = '{target}'\n", encoding="utf-8")
    result = runner.invoke(cli.app, [*ARGS, "--config", str(toml)])
    assert result.exit_code == 0, result.output
    assert '<html lang="de" data-lang="de" data-explicit="1">' in target.read_text(encoding="utf-8")


def test_timeline_in_other_languages():
    trip = {
        "outbound": {"departure": "2027-01-05T19:40"},
        "return": {"arrival": "2027-01-11T09:30"},
        "leave": {
            "total": 3,
            "leave_days": [
                {"date": "2027-01-07", "reason": "workday away", "kind": "away"},
                {"date": "2027-01-08", "reason": "workday away", "kind": "away"},
                {
                    "date": "2027-01-11",
                    "reason": "return lands 09:30, ...",
                    "kind": "return",
                    "params": {
                        "lands": "09:30",
                        "home": "09:50",
                        "access": 20,
                        "arrive_before": "08:30",
                    },
                },
            ],
            "free_days": [
                {"date": "2027-01-06", "reason": "holiday: Epiphany", "kind": "holiday"},
                {"date": "2027-01-09", "reason": "Saturday", "kind": "weekend"},
                {"date": "2027-01-10", "reason": "Sunday", "kind": "weekend"},
            ],
        },
    }
    de = timeline(trip, "de")
    assert 'title="Sa., 9. Jan. · Samstag"' in de
    assert "der Rückflug landet um 09:30, zu Hause um 09:50" in de
    assert "3 Urlaubstage → 7 Tage unterwegs" in de
    tr = timeline(trip, "tr")
    assert "3 izin günü → 7 gün tatil" in tr
    assert 'title="7 Oca Per · izin günü: seyahatte geçen iş günü"' in tr
