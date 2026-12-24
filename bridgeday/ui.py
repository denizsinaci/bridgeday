"""``bridgeday ui``: a local web interface for the same search as the CLI.

A small standard-library HTTP server (``http.server`` with a thread per
request) bound to 127.0.0.1 on a free port. It only answers requests that
carry the random per-session token: the browser opens ``/?token=…`` once,
which sets a cookie and redirects to ``/`` so the token leaves the address
bar. Requests whose Host is not this server (DNS rebinding) or whose Origin
is another site are refused, and every change also needs the token in a
header. Nothing is loaded from the network apart from the flight searches.

Searches run in a background thread per job; the page polls their progress
and shows the finished HTML report (:mod:`bridgeday.report`) in a frame.
Recent searches and the language choice are stored in the cache folder.
"""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable
from datetime import date, datetime
from html import escape
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import Any
from urllib.parse import parse_qs, urlsplit

from bridgeday import __version__
from bridgeday.airports import AirportDB
from bridgeday.config import ConfigError, SearchConfig, build_config, parse_time
from bridgeday.i18n import DEFAULT_LANG, LANGS, Translator, bundle, normalize_lang, system_lang
from bridgeday.names import Names
from bridgeday.search import PHASE_KEYS, SearchEngine, SearchPlan, build_plan, make_rules

log = logging.getLogger(__name__)

#: Largest request body accepted (a search form is well under 2 KiB).
MAX_BODY = 64 * 1024
MAX_RECENT = 20

#: Form fields and the ``build_config`` keys they map to.
TEXT_FIELDS = (
    "start",
    "end",
    "leave",
    "holiday_country",
    "holiday_state",
    "home_radius_km",
    "min_hours",
    "work_end",
    "max_stops",
    "dest_ground_km",
    "home_ground_km",
    "sort",
)
CODE_FIELDS = ("origins", "destinations")
FORM_FIELDS = frozenset(CODE_FIELDS + TEXT_FIELDS)
INT_FIELDS = ("leave", "max_stops")
FLOAT_FIELDS = ("home_radius_km", "min_hours", "dest_ground_km", "home_ground_km")


def default_state_dir() -> Path:
    from platformdirs import user_cache_dir

    return Path(user_cache_dir("bridgeday")) / "ui"


def _asset(name: str) -> str:
    return (files("bridgeday") / "data" / name).read_text(encoding="utf-8")


def _codes(value: Any) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, (list, tuple)) else str(value).replace(",", " ").split()
    return list(dict.fromkeys(str(i).strip().upper() for i in items if str(i).strip()))


def form_to_cli(form: dict[str, Any]) -> dict[str, Any]:
    """The web form as the values ``build_config`` takes from the command line.

    Empty fields become ``None`` (not given), so the CLI's defaults apply.
    """
    cli: dict[str, Any] = {}
    for key in CODE_FIELDS:
        codes = _codes(form.get(key))
        cli[key] = ",".join(codes) if codes else None
    for key in TEXT_FIELDS:
        value = form.get(key)
        text = "" if value is None else str(value).strip()
        cli[key] = text or None
    return cli


class FieldError(Exception):
    """One invalid form field, as a translation key and its parameters."""

    def __init__(self, field: str, key: str, **params: Any):
        super().__init__(key)
        self.field, self.key, self.params = field, key, params


#: pydantic error types → translation keys (``error.<key>``).
_PYDANTIC_KEYS = {
    "greater_than_equal": ("min", "ge"),
    "greater_than": ("min", "gt"),
    "less_than_equal": ("max", "le"),
    "less_than": ("max", "lt"),
    "int_parsing": ("integer", None),
    "int_from_float": ("integer", None),
    "float_parsing": ("number", None),
    "literal_error": ("choice", None),
    "time_parsing": ("time", None),
    "date_parsing": ("date", None),
    "date_from_datetime_parsing": ("date", None),
    "too_short": ("required", None),
    "end_before_start": ("end_before_start", None),
    "window_too_long": ("window_long", None),
}
#: Errors that belong to the form as a whole, shown on this field.
_FIELD_OF = {"end_before_start": "end", "window_too_long": "end", "nights_order": "leave"}


#: Valid values put in place of broken required fields while checking the rest.
_STAND_INS = {"origins": "AAA", "destinations": "ES", "leave": "0"}


class Validator:
    """Checks a form field by field (with translatable messages), then builds the config."""

    def __init__(self, db: AirportDB, names: Names):
        self.db = db
        self.names = names

    def check(self, form: dict[str, Any]) -> list[FieldError]:
        errors: list[FieldError] = []
        origins = _codes(form.get("origins"))
        if not origins:
            errors.append(FieldError("origins", "required"))
        for code in origins:
            if len(code) != 3 or code not in self.db:
                errors.append(FieldError("origins", "unknown_airport", code=code))
        destinations = _codes(form.get("destinations"))
        if not destinations:
            errors.append(FieldError("destinations", "required"))
        for code in destinations:
            known = (
                bool(self.db.in_country(code))
                if len(code) == 2
                else len(code) == 3 and code in self.db
            )
            if not known:
                errors.append(FieldError("destinations", "unknown_place", code=code))
        days: dict[str, date] = {}
        for key in ("start", "end"):
            text = str(form.get(key) or "").strip()
            if not text:
                errors.append(FieldError(key, "required"))
                continue
            try:
                days[key] = date.fromisoformat(text)
            except ValueError:
                errors.append(FieldError(key, "date"))
        # Also checked by SearchConfig, but only once every field is valid.
        if len(days) == 2 and days["end"] < days["start"]:
            errors.append(FieldError("end", "end_before_start"))
        if not str(form.get("leave") or "").strip():
            errors.append(FieldError("leave", "required"))
        for key in INT_FIELDS:
            text = str(form.get(key) or "").strip()
            if text and not text.lstrip("-").isdigit():
                errors.append(FieldError(key, "integer"))
        for key in FLOAT_FIELDS:
            text = str(form.get(key) or "").strip().replace(",", ".")
            if text:
                try:
                    float(text)
                except ValueError:
                    errors.append(FieldError(key, "number"))
        work_end = str(form.get("work_end") or "").strip()
        if work_end:
            try:
                parse_time(work_end)
            except ConfigError:
                errors.append(FieldError("work_end", "time"))
        errors += self._check_holidays(form, origins)
        return errors

    def _check_holidays(self, form: dict[str, Any], origins: list[str]) -> list[FieldError]:
        import holidays as holidays_lib

        supported = holidays_lib.list_supported_countries()
        country = str(form.get("holiday_country") or "").strip().upper()
        state = str(form.get("holiday_state") or "").strip().upper()
        if country and country not in supported:
            return [FieldError("holiday_country", "unknown_country", code=country)]
        if not state:
            return []
        effective = country or (
            self.db.get(origins[0]).country if origins and origins[0] in self.db else ""
        )
        regions = [r.upper() for r in supported.get(effective, [])]
        if state not in regions:
            return [
                FieldError(
                    "holiday_state",
                    "unknown_state",
                    state=state,
                    country=effective,
                    valid=", ".join(supported.get(effective, [])) or "—",
                )
            ]
        return []

    def config(self, form: dict[str, Any]) -> SearchConfig:
        """The validated :class:`SearchConfig`, or :class:`FormErrors`."""
        errors = self.check(form)
        cli = form_to_cli(form)
        for key in FLOAT_FIELDS:
            if cli[key]:
                cli[key] = cli[key].replace(",", ".")
        if errors:
            # Still run the real config with stand-ins for the broken fields, so
            # every other problem (ranges, date order) shows at the same time.
            broken = {e.field for e in errors}
            today = date.today().isoformat()
            stand_ins = {
                **_STAND_INS,
                # The other date, so the stand-in cannot cause a date-order error.
                "start": cli["end"] if "end" not in broken and cli["end"] else today,
                "end": cli["start"] if "start" not in broken and cli["start"] else today,
            }
            trial = {**cli, **{k: v for k, v in stand_ins.items() if k in broken}}
            for key in broken - set(stand_ins):
                trial[key] = None
            try:
                build_config(trial)
            except ConfigError as exc:
                errors += [e for e in _from_details(exc) if e.field in FORM_FIELDS - broken]
            raise FormErrors(errors)
        try:
            return build_config(cli)
        except ConfigError as exc:
            found = _from_details(exc)
            # Fields the form doesn't have (max_nights follows from leave) only
            # matter when nothing on the form explains the problem.
            shown = [e for e in found if e.field in FORM_FIELDS] or found
            raise FormErrors(shown) from None

    def plan(
        self, form: dict[str, Any], provider: Any
    ) -> tuple[SearchConfig, Any, str | None, SearchPlan]:
        config = self.config(form)
        try:
            rules, region = make_rules(config, self.db)
            plan = build_plan(config, self.db, provider, rules, holiday_region=region)
        except ConfigError as exc:
            field = "end" if "past" in str(exc) else ""
            key = "window_past" if "past" in str(exc) else "other"
            raise FormErrors([FieldError(field, key, message=str(exc))]) from None
        except (KeyError, ValueError) as exc:
            message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
            raise FormErrors([FieldError("", "other", message=message)]) from None
        return config, rules, region, plan


def _from_details(exc: ConfigError) -> list[FieldError]:
    if not exc.details:
        return [FieldError("", "other", message=str(exc))]
    errors = []
    for detail in exc.details:
        kind = detail["type"]
        field = detail["field"].split(".")[0] or _FIELD_OF.get(kind, "")
        key, limit = _PYDANTIC_KEYS.get(kind, ("other", None))
        params: dict[str, Any] = {"message": detail["message"]}
        if limit:
            params["limit"] = detail["ctx"].get(limit)
        if kind == "window_too_long":
            params["days"] = detail["ctx"].get("days")
        errors.append(FieldError(field, key, **params))
    return errors


class FormErrors(Exception):
    def __init__(self, errors: list[FieldError]):
        super().__init__("; ".join(e.key for e in errors))
        self.errors = errors


# ---------------------------------------------------------------------------
# Search jobs
# ---------------------------------------------------------------------------


class JobProgress:
    """The engine's progress protocol, recorded for polling."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.phase_key = "starting"
        self.total = 0
        self.done_count = 0

    def phase(self, name: str, total: int) -> None:
        with self.lock:
            self.phase_key = PHASE_KEYS.get(name, "sweep")
            self.total, self.done_count = total, 0

    def advance(self, n: int = 1) -> None:
        with self.lock:
            self.done_count += n

    def done(self) -> None:
        pass


class Job:
    """One search running in a background thread."""

    def __init__(
        self,
        form: dict[str, Any],
        config: SearchConfig,
        engine: SearchEngine,
        provider: Any,
        rules: Any,
        on_finish: Callable[[Job], None] | None = None,
    ):
        self.id = uuid.uuid4().hex[:12]
        self.form = form
        self.config = config
        self.engine = engine
        self.provider = provider
        self.rules = rules
        self.progress = JobProgress()
        engine.progress = self.progress
        self.status = "running"  # running | cancelling | done | cancelled | failed
        self.error = ""
        self.payload: dict[str, Any] | None = None
        self.started = time.monotonic()
        self.seconds = 0.0
        self._on_finish = on_finish
        self._reports: dict[str, str] = {}
        self.thread = threading.Thread(
            target=self._run, name=f"bridgeday-job-{self.id}", daemon=True
        )

    def start(self) -> Job:
        self.thread.start()
        return self

    def _run(self) -> None:
        from bridgeday.output import to_payload

        try:
            result = self.engine.run()
            if self.engine.cancelled:
                self.status = "cancelled"
            else:
                self.payload = to_payload(result, self.config, self.rules)
                self.status = "done"
        except Exception as exc:  # shown in the page; details in the log
            log.exception("search failed")
            self.error = str(exc) or type(exc).__name__
            self.status = "failed"
        finally:
            self.seconds = time.monotonic() - self.started
            if self._on_finish:
                self._on_finish(self)

    def cancel(self) -> None:
        if self.status == "running":
            self.status = "cancelling"
            self.engine.cancel()

    def report(self, lang: str, names: Names) -> str:
        from bridgeday.report import render_html

        assert self.payload is not None
        if lang not in self._reports:
            self._reports[lang] = render_html(self.payload, lang=lang, names=names)
        return self._reports[lang]

    def snapshot(self) -> dict[str, Any]:
        with self.progress.lock:
            phase, total, done = (
                self.progress.phase_key,
                self.progress.total,
                self.progress.done_count,
            )
        trips = len(self.payload["results"]) if self.payload else 0
        return {
            "id": self.id,
            "status": self.status,
            "phase": phase,
            "total": total,
            "done": done,
            "requests": int(getattr(self.provider, "requests", 0)),
            "cache_hits": int(getattr(self.provider, "cache_hits", 0)),
            "seconds": round(self.seconds or time.monotonic() - self.started, 1),
            "trips": trips,
            "error": self.error,
        }


# ---------------------------------------------------------------------------
# Application state (everything the request handler needs)
# ---------------------------------------------------------------------------


def _default_provider_factory(config: SearchConfig) -> Any:
    from bridgeday import cli

    return cli._make_provider(config, use_cache=config.use_cache)


class UIApp:
    """The web UI without the HTTP layer: validation, jobs, recent searches, settings."""

    def __init__(
        self,
        db: AirportDB | None = None,
        state_dir: Path | None = None,
        provider_factory: Callable[[SearchConfig], Any] | None = None,
        token: str | None = None,
    ):
        self.db = db or AirportDB.load()
        self.names = Names(self.db)
        self.validator = Validator(self.db, self.names)
        self.state_dir = state_dir or default_state_dir()
        self.provider_factory = provider_factory or _default_provider_factory
        self.token = token or secrets.token_urlsafe(32)
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.stopped = threading.Event()

    # -- localized text ------------------------------------------------------------

    @staticmethod
    def all_langs(render: Callable[[Translator], str]) -> dict[str, str]:
        return {lang: render(Translator(lang)) for lang in LANGS}

    def error_texts(self, errors: list[FieldError]) -> list[dict[str, Any]]:
        def text(err: FieldError) -> Callable[[Translator], str]:
            def render(t: Translator) -> str:
                params = dict(err.params)
                if "country" in params and err.key == "unknown_state":
                    params["country"] = self.names.country(params["country"], t.lang)
                if "limit" in params and isinstance(params["limit"], (int, float)):
                    params["limit"] = t.number(
                        params["limit"], 0 if float(params["limit"]).is_integer() else 1
                    )
                return t.t(f"error.{err.key}", **params)

            return render

        return [{"field": e.field, "text": self.all_langs(text(e))} for e in errors]

    def labels(self, codes: list[str]) -> dict[str, dict[str, str]]:
        """Display names for airport and country codes, in every language."""
        out = {}
        for code in codes:
            code = code.upper()
            if len(code) == 2 and code in self.names.countries:
                out[code] = {lang: self.names.country(code, lang) for lang in LANGS}
            elif code in self.db:
                out[code] = {lang: self.names.full(code, lang) for lang in LANGS}
        return out

    # -- API -------------------------------------------------------------------------

    def suggest(self, query: str, lang: str, kinds: str) -> list[dict[str, Any]]:
        wanted = tuple(k for k in kinds.split(",") if k in ("airport", "country")) or ("airport",)
        matches = self.names.search(query, normalize_lang(lang), kinds=wanted)
        out = []
        for match in matches:
            entry = match.to_dict()
            entry["labels"] = self.labels([match.code]).get(match.code, {})
            if match.kind == "country":
                n = int(match.detail)
                entry["detail"] = {x: Translator(x).count("airports", n) for x in LANGS}
            else:
                cc = self.names.country_of(match.code)
                entry["detail"] = {x: self.names.country(cc, x) for x in LANGS}
            out.append(entry)
        return out

    def regions(self, country: str, airport: str = "") -> list[dict[str, str]]:
        """Holiday regions of ``country`` (or else of ``airport``'s country), with names."""
        import holidays as holidays_lib

        code = country.upper()
        if not code and airport.upper() in self.db:
            code = self.db.get(airport).country
        supported = holidays_lib.list_supported_countries()
        if code not in supported:
            return []
        names: dict[str, str] = {}
        try:
            aliases = holidays_lib.country_holidays(code).subdivisions_aliases
            for name, sub in aliases.items():
                names.setdefault(sub, name)
        except Exception:  # pragma: no cover - depends on the holidays version
            pass
        return [{"code": sub, "name": names.get(sub, "")} for sub in supported[code]]

    def holiday_countries(self) -> list[dict[str, Any]]:
        import holidays as holidays_lib

        supported = holidays_lib.list_supported_countries()
        return [
            {"code": cc, "names": {lang: self.names.country(cc, lang) for lang in LANGS}}
            for cc in sorted(self.names.countries)
            if cc in supported
        ]

    def plan(self, form: dict[str, Any]) -> dict[str, Any]:
        try:
            config = self.validator.config(form)
            provider = self.provider_factory(config)
            config, rules, _region, plan = self.validator.plan(form, provider)
        except FormErrors as exc:
            return {"ok": False, "errors": self.error_texts(exc.errors)}
        return {
            "ok": True,
            "html": self.all_langs(lambda t: self.plan_html(t, config, plan, rules)),
        }

    def plan_html(self, t: Translator, config: SearchConfig, plan: SearchPlan, rules: Any) -> str:
        from bridgeday.output import weekday_holidays

        def e(value: object) -> str:
            return escape(str(value), quote=True)

        lang = t.lang
        homes = t.join([e(self.names.full(c, lang)) for c in plan.homes])
        by_country: dict[str, int] = {}
        for code in plan.destinations:
            cc = self.names.country_of(code)
            by_country[cc] = by_country.get(cc, 0) + 1
        dests = t.join(
            [
                f"{e(self.names.country(cc, lang))} ({e(t.count('airports', n))})"
                for cc, n in sorted(by_country.items(), key=lambda kv: -kv[1])
            ]
        )
        if plan.outbound_dates:
            dates = t.t(
                "plan.dates_value",
                n=len(plan.outbound_dates),
                first=t.day(plan.outbound_dates[0]),
                last=t.day(plan.outbound_dates[-1]),
            )
        else:
            dates = "0"
        region = plan.holiday_region or ""
        country, _, state = region.partition("-")
        holiday_text = self.names.country(country, lang) if country else t.t("report.holidays_none")
        if state:
            holiday_text = t.t("report.holiday_region", country=holiday_text, state=state)
        from bridgeday.calendar import holiday_names

        listed = weekday_holidays(config, rules)
        localized = holiday_names(plan.holiday_region, [d for d, _ in listed], [lang])
        if listed:
            chips = t.join(
                [f"{t.day(d)} · {localized.get(d, {}).get(lang) or name}" for d, name in listed]
            )
            holiday_text += f" — {chips}"
        requests = t.t(
            "plan.requests_value",
            calendar=t.number(plan.phase1_requests),
            refine=t.number(plan.max_refine_requests(config.refine_airports)),
            verify=t.number(2 * config.candidates),
        )
        rows = [
            (t.t("plan.homes"), homes),
            (t.t("plan.destinations"), dests),
            (t.t("plan.dates"), e(dates)),
            (t.t("plan.returns"), e(len(plan.return_dates))),
            (t.t("plan.holidays"), e(holiday_text)),
            (t.t("plan.requests"), e(requests)),
        ]
        body = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in rows)
        notes = "".join(f'<p class="note">{e(n)}</p>' for n in self._plan_notes(t, plan))
        return f'<h2>{e(t.t("plan.title"))}</h2><dl class="facts plan-facts">{body}</dl>{notes}'

    def _plan_notes(self, t: Translator, plan: SearchPlan) -> list[str]:
        out = []
        for item in plan.note_items:
            params = dict(item["params"])
            if "country" in params:
                params["country"] = self.names.country(params["country"], t.lang)
            if "place" in params:
                params["place"] = self.names.place(params["place"], t.lang)
            if "date" in params:
                params["date"] = t.day_year(date.fromisoformat(params["date"]))
            out.append(t.t(f"note.{item['key']}", **params))
        return out

    def start_search(self, form: dict[str, Any]) -> dict[str, Any]:
        try:
            config = self.validator.config(form)
            provider = self.provider_factory(config)
            config, rules, _region, plan = self.validator.plan(form, provider)
        except FormErrors as exc:
            return {"ok": False, "errors": self.error_texts(exc.errors)}
        engine = SearchEngine(config, provider, self.db, rules, plan)
        with self.lock:
            for job in self.jobs.values():
                job.cancel()  # one search at a time
            job = Job(form, config, engine, provider, rules, on_finish=self._finished)
            self.jobs[job.id] = job
        job.start()
        return {"ok": True, "job": job.snapshot()}

    def _finished(self, job: Job) -> None:
        if job.status == "done":
            self.remember(job)

    def job(self, job_id: str) -> Job | None:
        with self.lock:
            return self.jobs.get(job_id)

    def cancel_all(self) -> None:
        with self.lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            job.cancel()

    # -- recent searches and settings ------------------------------------------------

    @property
    def recent_path(self) -> Path:
        return self.state_dir / "recent.json"

    @property
    def settings_path(self) -> Path:
        return self.state_dir / "settings.json"

    def _read(self, path: Path, default: Any) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _write(self, path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    def remember(self, job: Job) -> None:
        """Add a finished search to the recent list (newest first, no duplicates)."""
        form = {
            k: job.form.get(k)
            for k in (*CODE_FIELDS, *TEXT_FIELDS)
            if job.form.get(k) not in (None, "", [])
        }
        best = None
        if job.payload and job.payload["results"]:
            cheapest = min(job.payload["results"], key=lambda t: t["price"])
            best = {"price": cheapest["price"], "currency": cheapest["currency"]}
        entry = {
            "id": job.id,
            "saved": datetime.now().isoformat(timespec="seconds"),
            "form": form,
            "trips": len(job.payload["results"]) if job.payload else 0,
            "best": best,
        }
        with self.lock:
            recent = [r for r in self._read(self.recent_path, []) if r.get("form") != form]
            self._write(self.recent_path, [entry, *recent][:MAX_RECENT])

    def recent(self) -> list[dict[str, Any]]:
        entries = self._read(self.recent_path, [])
        out = []
        for entry in entries if isinstance(entries, list) else []:
            form: dict[str, Any] = entry.get("form") or {}
            try:
                title = {lang: self._recent_title(Translator(lang), form) for lang in LANGS}
            except (KeyError, ValueError, TypeError):
                continue  # written by another version, or edited by hand
            summary = {lang: self._recent_summary(Translator(lang), entry) for lang in LANGS}
            out.append(
                {
                    "id": entry.get("id"),
                    "form": form,
                    "title": title,
                    "summary": summary,
                    "labels": self.labels(
                        _codes(form.get("origins")) + _codes(form.get("destinations"))
                    ),
                }
            )
        return out

    def _recent_title(self, t: Translator, form: dict[str, Any]) -> str:
        lang = t.lang
        homes = t.join([self.names.short(c, lang) for c in _codes(form.get("origins"))])
        dests = t.join(
            [
                self.names.place(c, lang) if len(c) == 2 else self.names.short(c, lang)
                for c in _codes(form.get("destinations"))
            ]
        )
        first, last = date.fromisoformat(form["start"]), date.fromisoformat(form["end"])
        leave = t.count("leave_days", int(form.get("leave") or 0))
        return f"{homes} → {dests} · {t.day_range(first, last)} {last.year} · {leave}"

    def _recent_summary(self, t: Translator, entry: dict[str, Any]) -> str:
        best = entry.get("best")
        if not best:
            return t.t("recent.none_found")
        return t.t(
            "recent.summary",
            trips=t.count("trips", entry.get("trips", 0)),
            price=t.money(best["price"], best["currency"]),
        )

    def forget(self, entry_id: str) -> None:
        with self.lock:
            recent = [r for r in self._read(self.recent_path, []) if r.get("id") != entry_id]
            self._write(self.recent_path, recent)

    def lang(self) -> str:
        """The language chosen in the page; until then, the system's."""
        settings = self._read(self.settings_path, {})
        chosen = settings.get("lang") if isinstance(settings, dict) else None
        return normalize_lang(chosen) if chosen else system_lang()

    def set_lang(self, lang: str) -> str:
        chosen = normalize_lang(lang)
        settings = self._read(self.settings_path, {})
        settings = settings if isinstance(settings, dict) else {}
        settings["lang"] = chosen
        self._write(self.settings_path, settings)
        return chosen

    # -- the page --------------------------------------------------------------------

    def page(self) -> str:
        lang = self.lang()
        boot: dict[str, Any] = {
            "lang": lang,
            "langs": list(LANGS),
            "csrf": self.token,
            "version": __version__,
            "i18n": {lang: bundle(lang) for lang in LANGS},
            "holidayCountries": self.holiday_countries(),
            "today": date.today().isoformat(),
        }
        data = json.dumps(boot, ensure_ascii=False).replace("<", "\\u003c")
        title = escape(Translator(lang).t("ui.title"))
        return Template(_asset("ui.html")).substitute(lang=lang, title=title, bootstrap=data)


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------

STATIC = {"ui.js": "text/javascript", "ui.css": "text/css", "report.css": "text/css"}

PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; "
    "frame-ancestors 'none'"
)


def report_csp() -> str:
    from bridgeday.report import csp_hash, inline_assets

    css, script = inline_assets()
    return (
        f"default-src 'none'; script-src {csp_hash(script)}; style-src {csp_hash(css)}; "
        "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    )


class Handler(BaseHTTPRequestHandler):
    server: UIServer
    server_version = "bridgeday"
    sys_version = ""

    # -- plumbing --------------------------------------------------------------------

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("%s %s", self.address_string(), format % args)

    @property
    def app(self) -> UIApp:
        return self.server.app

    def _send(
        self,
        status: int,
        body: bytes | str,
        content_type: str = "application/json",
        headers: dict[str, str] | None = None,
        csp: str = PAGE_CSP,
    ) -> None:
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", csp)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, data: Any, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False))

    def _deny(self, status: int = HTTPStatus.FORBIDDEN, message: str = "forbidden") -> None:
        self._send(status, message, "text/plain")

    @property
    def cookie_name(self) -> str:
        return f"bridgeday_{self.server.server_address[1]}"

    def _host_ok(self) -> bool:
        """Only this server's own address: blocks DNS-rebinding pages."""
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").lower()
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        port = self.server.server_address[1]
        return origin.lower() in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _token_from_cookie(self) -> str:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:
            return ""
        morsel = cookie.get(self.cookie_name)
        return morsel.value if morsel else ""

    def _valid(self, token: str) -> bool:
        return bool(token) and hmac.compare_digest(token.encode(), self.app.token.encode())

    def _authorized(self, query: dict[str, list[str]]) -> bool:
        return self._valid(self._token_from_cookie()) or self._valid(
            (query.get("token") or [""])[0]
        )

    def _body(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0 or length > MAX_BODY:
            return None
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    # -- routes ----------------------------------------------------------------------

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        if not self._host_ok():
            return self._deny(HTTPStatus.MISDIRECTED_REQUEST, "wrong host")
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        if not self._authorized(query):
            return self._deny(HTTPStatus.FORBIDDEN, "Open the link that bridgeday ui printed.")
        path = url.path
        if "token" in query:
            # Move the token from the address bar into a cookie.
            cookie = f"{self.cookie_name}={self.app.token}; HttpOnly; SameSite=Strict; Path=/"
            headers = {"Location": path, "Set-Cookie": cookie}
            return self._send(HTTPStatus.SEE_OTHER, "", "text/plain", headers)
        if path == "/":
            return self._send(200, self.app.page(), "text/html")
        if path.startswith("/static/"):
            name = path.removeprefix("/static/")
            if name not in STATIC:
                return self._deny(HTTPStatus.NOT_FOUND, "not found")
            return self._send(200, _asset(name), STATIC[name])
        if path == "/api/airports":
            q = (query.get("q") or [""])[0][:80]
            lang = (query.get("lang") or [DEFAULT_LANG])[0]
            kinds = (query.get("kinds") or ["airport"])[0]
            return self._json(self.app.suggest(q, lang, kinds))
        if path == "/api/labels":
            codes = _codes((query.get("codes") or [""])[0])[:50]
            return self._json(self.app.labels(codes))
        if path == "/api/regions":
            country = (query.get("country") or [""])[0][:3]
            airport = (query.get("airport") or [""])[0][:3]
            return self._json(self.app.regions(country, airport))
        if path == "/api/recent":
            return self._json(self.app.recent())
        if path.startswith("/api/jobs/"):
            job = self.app.job(path.removeprefix("/api/jobs/"))
            return (
                self._json(job.snapshot())
                if job
                else self._deny(HTTPStatus.NOT_FOUND, "no such job")
            )
        if path.startswith("/report/"):
            job = self.app.job(path.removeprefix("/report/"))
            if job is None or job.payload is None:
                return self._deny(HTTPStatus.NOT_FOUND, "no such report")
            lang = normalize_lang((query.get("lang") or [self.app.lang()])[0])
            html = job.report(lang, self.app.names)
            return self._send(
                200, html, "text/html", {"X-Frame-Options": "SAMEORIGIN"}, csp=report_csp()
            )
        return self._deny(HTTPStatus.NOT_FOUND, "not found")

    def do_POST(self) -> None:
        if not self._host_ok():
            return self._deny(HTTPStatus.MISDIRECTED_REQUEST, "wrong host")
        if not self._origin_ok():
            return self._deny(HTTPStatus.FORBIDDEN, "wrong origin")
        query = parse_qs(urlsplit(self.path).query)
        header = self.headers.get("X-Bridgeday-Token") or ""
        if not (self._authorized(query) and self._valid(header)):
            return self._deny(HTTPStatus.FORBIDDEN, "missing token")
        body = self._body()
        if body is None:
            return self._deny(HTTPStatus.BAD_REQUEST, "invalid request body")
        path = urlsplit(self.path).path
        if path == "/api/plan":
            return self._json(self.app.plan(body.get("form") or {}))
        if path == "/api/search":
            return self._json(self.app.start_search(body.get("form") or {}))
        if path.startswith("/api/jobs/") and path.endswith("/cancel"):
            job = self.app.job(path.removeprefix("/api/jobs/").removesuffix("/cancel"))
            if job is None:
                return self._deny(HTTPStatus.NOT_FOUND, "no such job")
            job.cancel()
            return self._json(job.snapshot())
        if path == "/api/settings":
            return self._json({"lang": self.app.set_lang(str(body.get("lang") or ""))})
        if path == "/api/recent/forget":
            self.app.forget(str(body.get("id") or ""))
            return self._json({"ok": True})
        if path == "/api/quit":
            self._json({"ok": True})
            self.server.stop_soon()
            return None
        return self._deny(HTTPStatus.NOT_FOUND, "not found")


class UIServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, app: UIApp, port: int = 0):
        self.app = app
        super().__init__(("127.0.0.1", port), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/?token={self.app.token}"

    def stop_soon(self) -> None:
        """Stop serving from another thread (a request handler cannot wait for itself)."""
        self.app.cancel_all()
        self.app.stopped.set()
        threading.Thread(target=self.shutdown, daemon=True).start()


def serve(port: int = 0, open_browser: bool = True, echo: Callable[[str], None] = print) -> None:
    """Run the UI until Ctrl-C or the page's Quit button."""
    app = UIApp()
    server = UIServer(app, port)
    echo(f"bridgeday {__version__} is running at {server.url}")
    echo("Keep this window open while you use it; press Ctrl-C (or Quit in the page) to stop.")
    if open_browser:
        webbrowser.open(server.url)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        echo("Stopping…")
    finally:
        app.cancel_all()
        server.server_close()
    echo("bridgeday ui stopped. Finished flight searches are cached for next time.")
