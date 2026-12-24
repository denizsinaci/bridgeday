"""The web UI: form → config, validation messages, token checks, jobs and state."""

import http.client
import json
import re
import threading
import time
from datetime import date

import pytest
from fakes import FakeProvider, load_fixture

from bridgeday import search, ui
from bridgeday.airports import AirportDB
from bridgeday.config import build_config
from bridgeday.providers.base import CachingProvider
from bridgeday.ui import UIApp, UIServer, form_to_cli

FORM = {
    "origins": ["NUE", "MUC"],
    "destinations": ["ES"],
    "start": "2027-01-01",
    "end": "2027-01-31",
    "leave": "2",
    "holiday_country": "DE",
    "holiday_state": "BY",
    "home_radius_km": "",
    "min_hours": "",
    "work_end": "",
    "max_stops": "1",
    "dest_ground_km": "",
    "home_ground_km": "",
    "sort": "price",
}


@pytest.fixture(autouse=True)
def fixed_today_and_language(monkeypatch):
    monkeypatch.setattr(search, "today", lambda: date(2026, 12, 1))
    monkeypatch.setattr(ui, "system_lang", lambda: "en")


@pytest.fixture(scope="module")
def db():
    return AirportDB.load()


@pytest.fixture
def app(tmp_path, db):
    legs = load_fixture("spain_jan2027.json")
    return UIApp(
        db=db,
        state_dir=tmp_path / "ui",
        provider_factory=lambda config: CachingProvider(FakeProvider(legs)),
        token="test-token-123",
    )


# -- form → config ---------------------------------------------------------------


def test_form_maps_onto_the_cli_config():
    cli = form_to_cli(FORM)
    assert cli["origins"] == "NUE,MUC" and cli["destinations"] == "ES"
    assert cli["home_radius_km"] is None and cli["work_end"] is None  # empty → CLI default
    from_form = build_config(cli)
    from_cli = build_config(
        {
            "origins": "NUE,MUC",
            "destinations": "ES",
            "start": "2027-01-01",
            "end": "2027-01-31",
            "leave": 2,
            "holiday_country": "DE",
            "holiday_state": "BY",
            "max_stops": 1,
            "sort": "price",
        }
    )
    assert from_form == from_cli


def test_advanced_fields_reach_the_config(app):
    form = {
        **FORM,
        "home_radius_km": "150",
        "min_hours": "36",
        "work_end": "16:30",
        "max_stops": "0",
        "dest_ground_km": "200,5",
        "home_ground_km": "100",
        "sort": "value",
    }
    config = app.validator.config(form)
    assert config.home_radius_km == 150 and config.min_hours == 36
    assert f"{config.work_end:%H:%M}" == "16:30" and config.max_stops == 0
    assert config.dest_ground_km == 200.5 and config.home_ground_km == 100
    assert config.sort == "value"
    assert form_to_cli({"origins": "nue muc"})["origins"] == "NUE,MUC"


def errors_of(answer):
    assert answer["ok"] is False
    return {e["field"]: e["text"] for e in answer["errors"]}


def test_invalid_form_reports_every_field_in_three_languages(app):
    form = {**FORM, "destinations": [], "end": "2026-12-30", "leave": "45", "home_radius_km": "x"}
    errors = errors_of(app.plan(form))
    assert set(errors) == {"destinations", "end", "leave", "home_radius_km"}
    assert errors["destinations"] == {
        "en": "Required.",
        "tr": "Zorunlu alan.",
        "de": "Pflichtfeld.",
    }
    assert errors["leave"]["en"] == "Must be at most 30."
    assert errors["leave"]["de"] == "Höchstens 30."
    assert errors["end"]["en"] == "Must be on or after the start date."
    assert errors["home_radius_km"]["tr"] == "Bir sayı girin."


def test_unknown_codes_and_regions(app):
    errors = errors_of(app.plan({**FORM, "origins": ["QQQ"], "destinations": ["XX"]}))
    assert errors["origins"]["en"] == "Unknown airport: QQQ."
    assert errors["destinations"]["en"] == "Not a known country or airport: XX."
    errors = errors_of(app.plan({**FORM, "holiday_state": "ZZ"}))
    assert errors["holiday_state"]["de"].startswith("Unbekannte Region ZZ für Deutschland.")


def test_pydantic_ranges_come_from_the_same_config(app):
    errors = errors_of(app.plan({**FORM, "max_stops": "3", "min_hours": "-1"}))
    assert errors["max_stops"]["en"] == "Must be at most 2."
    assert errors["min_hours"]["en"] == "Must be at least 0."


def test_window_in_the_past(app):
    errors = errors_of(app.plan({**FORM, "start": "2026-01-01", "end": "2026-01-31"}))
    assert errors["end"]["en"] == "The travel window is entirely in the past."


def test_plan_is_rendered_in_every_language(app):
    answer = app.plan(FORM)
    assert answer["ok"] is True
    html = answer["html"]
    assert set(html) == {"en", "tr", "de"}
    assert "Nuremberg – Albrecht Dürer (NUE)" in html["en"]
    assert "Spain (42 airports)" in html["en"]
    assert "Spanien (42 Flughäfen)" in html["de"]
    assert "Heilige Drei Könige" in html["de"]
    assert "İspanya" in html["tr"]
    assert "Requests to Google Flights" in html["en"]


# -- search jobs -----------------------------------------------------------------


def wait_for(job, statuses=("done", "cancelled", "failed"), timeout=30.0):
    deadline = time.monotonic() + timeout
    while job.status not in statuses:
        assert time.monotonic() < deadline, job.snapshot()
        time.sleep(0.02)
    job.thread.join(timeout)
    return job


def test_job_runs_to_a_report_and_is_remembered(app):
    started = app.start_search(FORM)
    assert started["ok"] is True
    job = wait_for(app.job(started["job"]["id"]))
    snap = job.snapshot()
    assert snap["status"] == "done" and snap["trips"] == 10
    assert snap["phase"] == "verify" and snap["done"] == snap["total"] > 0
    assert snap["requests"] > 0
    html = job.report("de", app.names)
    assert 'data-explicit="1"' in html and '<html lang="de"' in html
    recent = app.recent()
    assert len(recent) == 1
    assert recent[0]["form"]["origins"] == ["NUE", "MUC"]
    assert recent[0]["title"]["de"].startswith("Nürnberg (NUE), München (MUC) → Spanien")
    assert recent[0]["summary"]["en"] == "10 trips, from €38"
    assert recent[0]["labels"]["ES"]["tr"] == "İspanya"


def test_same_search_twice_is_listed_once(app):
    for _ in range(2):
        wait_for(app.job(app.start_search(FORM)["job"]["id"]))
    assert len(app.recent()) == 1
    app.forget(app.recent()[0]["id"])
    assert app.recent() == []


class BlockingProvider(FakeProvider):
    """Holds every request until released, so a job stays running."""

    def __init__(self, legs):
        super().__init__(legs)
        self.release = threading.Event()
        self.entered = threading.Event()

    def flights(self, origin, dest, day):
        self.entered.set()
        self.release.wait(10)
        return super().flights(origin, dest, day)


def test_cancel_stops_a_running_job(tmp_path, db):
    provider = BlockingProvider(load_fixture("spain_jan2027.json"))
    app = UIApp(db=db, state_dir=tmp_path, provider_factory=lambda c: CachingProvider(provider))
    job = app.job(app.start_search(FORM)["job"]["id"])
    assert provider.entered.wait(10)
    assert job.snapshot()["status"] == "running"
    job.cancel()
    assert job.status == "cancelling"
    provider.release.set()
    wait_for(job)
    assert job.status == "cancelled" and job.payload is None
    assert app.recent() == []  # only finished searches are remembered


def test_failed_job_reports_the_error(app, monkeypatch):
    def explode(self):
        raise RuntimeError("boom")

    monkeypatch.setattr(ui.SearchEngine, "run", explode)
    job = wait_for(app.job(app.start_search(FORM)["job"]["id"]))
    assert job.status == "failed" and job.snapshot()["error"] == "boom"
    assert app.recent() == []


def test_language_setting_is_stored(app):
    assert app.lang() == "en"  # default
    assert app.set_lang("tr") == "tr"
    assert app.lang() == "tr"
    assert app.set_lang("fr") == "en"
    assert "settings.json" in {p.name for p in app.state_dir.iterdir()}


def test_page_opens_in_the_system_language_until_one_is_chosen(app, monkeypatch):
    monkeypatch.setattr(ui, "system_lang", lambda: "tr")
    assert app.lang() == "tr" and '<html lang="tr"' in app.page()
    app.set_lang("en")
    assert app.lang() == "en" and '<html lang="en"' in app.page()


def test_suggestions_carry_labels_in_every_language(app):
    first = app.suggest("münchen", "de", "airport")[0]
    assert first["code"] == "MUC"
    assert first["labels"] == {
        "en": "Munich – Franz Josef Strauss (MUC)",
        "tr": "Münih – Franz Josef Strauss (MUC)",
        "de": "München – Franz Josef Strauss (MUC)",
    }
    assert first["detail"]["tr"] == "Almanya"
    country = app.suggest("ispanya", "tr", "country,airport")[0]
    assert country["code"] == "ES" and country["detail"]["de"] == "42 Flughäfen"
    assert [r["code"] for r in app.regions("", "NUE")][:2] == ["BB", "BE"]
    assert {"code": "BY", "name": "Bayern"} in app.regions("DE")


# -- the HTTP layer ----------------------------------------------------------------


@pytest.fixture
def server(app):
    srv = UIServer(app)
    thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(server, method, path, body=None, headers=None, host=None):
    port = server.server_address[1]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    all_headers = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        all_headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=all_headers)
    response = conn.getresponse()
    payload = response.read()
    conn.close()
    return response, payload


def test_requests_without_the_token_are_refused(server):
    for path in ("/", "/api/recent", "/api/airports?q=nue", "/static/ui.js", "/report/x"):
        response, _ = request(server, "GET", path)
        assert response.status == 403, path
    response, _ = request(server, "GET", "/?token=wrong")
    assert response.status == 403
    response, _ = request(server, "GET", "/", headers={"Cookie": "bridgeday_1=test-token-123"})
    assert response.status == 403  # another session's cookie name


def test_token_moves_into_a_cookie(server, app):
    response, _ = request(server, "GET", f"/?token={app.token}")
    assert response.status == 303 and response.getheader("Location") == "/"
    cookie = response.getheader("Set-Cookie")
    port = server.server_address[1]
    assert cookie.startswith(f"bridgeday_{port}={app.token};")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    response, page = request(server, "GET", "/", headers={"Cookie": cookie.split(";")[0]})
    assert response.status == 200
    assert b'id="bootstrap"' in page and b"/static/ui.js" in page
    assert "script-src 'self'" in response.getheader("Content-Security-Policy")
    assert response.getheader("X-Content-Type-Options") == "nosniff"


def test_wrong_host_is_refused_even_with_the_token(server, app):
    response, _ = request(server, "GET", f"/?token={app.token}", host="attacker.example:80")
    assert response.status == 421


def test_changes_need_the_token_header_and_our_origin(server, app):
    port = server.server_address[1]
    cookie = {"Cookie": f"bridgeday_{port}={app.token}"}
    body = {"lang": "de"}
    response, _ = request(server, "POST", "/api/settings", body, cookie)
    assert response.status == 403  # cookie alone is not enough
    token = {**cookie, "X-Bridgeday-Token": app.token}
    evil = {**token, "Origin": "https://attacker.example"}
    response, _ = request(server, "POST", "/api/settings", body, evil)
    assert response.status == 403
    response, payload = request(server, "POST", "/api/settings", body, token)
    assert response.status == 200 and json.loads(payload) == {"lang": "de"}
    response, _ = request(
        server, "POST", "/api/settings", None, {**token, "Content-Length": "999999"}
    )
    assert response.status == 400


def test_search_over_http_and_report_frame(server, app):
    port = server.server_address[1]
    headers = {"Cookie": f"bridgeday_{port}={app.token}", "X-Bridgeday-Token": app.token}
    response, payload = request(server, "POST", "/api/search", {"form": FORM}, headers)
    job_id = json.loads(payload)["job"]["id"]
    wait_for(app.job(job_id))
    response, payload = request(server, "GET", f"/api/jobs/{job_id}", headers=headers)
    assert json.loads(payload)["status"] == "done"
    response, page = request(server, "GET", f"/report/{job_id}?lang=tr", headers=headers)
    assert response.status == 200 and b'<html lang="tr"' in page
    csp = response.getheader("Content-Security-Policy")
    assert "script-src 'sha256-" in csp and "frame-ancestors 'self'" in csp


def test_quit_stops_the_server(server, app):
    port = server.server_address[1]
    headers = {"Cookie": f"bridgeday_{port}={app.token}", "X-Bridgeday-Token": app.token}
    response, _ = request(server, "POST", "/api/quit", {}, headers)
    assert response.status == 200
    assert app.stopped.wait(5)


def test_server_listens_on_loopback_only(app):
    srv = UIServer(app)
    try:
        assert srv.server_address[0] == "127.0.0.1"
        assert srv.server_address[1] > 0  # a free port picked by the system
        assert srv.url == f"http://127.0.0.1:{srv.server_address[1]}/?token={app.token}"
    finally:
        srv.server_close()


def test_bridgeday_ui_command(monkeypatch, capsys):
    from bridgeday import cli

    monkeypatch.setattr("sys.argv", ["bridgeday", "ui", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 0
    out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)  # CI forces colours
    assert "--no-browser" in out and "--port" in out
    served = {}
    monkeypatch.setattr("bridgeday.ui.serve", lambda **kw: served.update(kw))
    monkeypatch.setattr("sys.argv", ["bridgeday", "ui", "--no-browser", "--port", "0"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code in (0, None)
    assert served["open_browser"] is False and served["port"] == 0
