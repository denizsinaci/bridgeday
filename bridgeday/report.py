"""Self-contained HTML report, built from the same data as ``--format json``.

Everything (CSS, JavaScript, data) is inline: the page works offline, loads
nothing from the network, and links only to Google Flights booking pages.
The report is rendered once per language (English, Turkish, German) into
panes that a switcher at the top shows and hides, so changing the language
is instant and needs no new search. The trip cards are plain HTML, so the
report reads fine without JavaScript (in its default language); the script
adds the language switch, filtering and sorting.
"""

from __future__ import annotations

import base64
import hashlib
import webbrowser
from datetime import date, datetime, timedelta
from html import escape
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import Any

from bridgeday.i18n import DEFAULT_LANG, LANGS, Translator, normalize_lang
from bridgeday.names import Names

#: The only external links the report contains.
GOOGLE_FLIGHTS = "https://www.google.com/travel/flights"


def default_report_path(now: datetime | None = None) -> Path:
    """``<user cache dir>/bridgeday/reports/bridgeday-YYYYmmdd-HHMMSS.html``."""
    from platformdirs import user_cache_dir

    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return Path(user_cache_dir("bridgeday")) / "reports" / f"bridgeday-{stamp}.html"


def write_report(
    payload: dict[str, Any],
    path: Path | None,
    open_browser: bool,
    lang: str | None = None,
    names: Names | None = None,
) -> Path:
    """Write the report to ``path`` (default: the cache dir) and optionally open it."""
    target = path or default_report_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(payload, lang=lang, names=names), encoding="utf-8")
    if open_browser:
        webbrowser.open(target.resolve().as_uri())
    return target


def default_names() -> Names:
    from bridgeday.airports import AirportDB

    return Names(AirportDB.load())


# -- small helpers -------------------------------------------------------------


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _day(iso: str) -> date:
    return date.fromisoformat(iso[:10])


def _time(iso: str) -> str:
    return iso[11:16]


def _link(url: str | None, label: str) -> str:
    if not url or not url.startswith(GOOGLE_FLIGHTS):
        return ""
    return (
        f'<a class="book" href="{_e(url)}" target="_blank" rel="noopener noreferrer">'
        f"{_e(label)} ↗</a>"
    )


class _Pane:
    """Renders the report in one language."""

    def __init__(self, payload: dict[str, Any], t: Translator, names: Names):
        self.payload = payload
        self.t = t
        self.names = names
        self.lang = t.lang
        self.holiday_names: dict[str, dict[str, str]] = payload["plan"].get("holiday_names") or {}

    def h(self, key: str, **html: Any) -> str:
        """Translation ``key`` as HTML, filled with ``html`` pieces that are already escaped."""
        return _e(self.t.raw(key)).format(**html)

    # -- names -----------------------------------------------------------------

    def full(self, code: str) -> str:
        return _e(self.names.full(code, self.lang))

    def short(self, code: str) -> str:
        """``Milan (BGY)``, with the full name on hover."""
        return (
            f'<span class="place" title="{self.full(code)}">'
            f"{_e(self.names.short(code, self.lang))}</span>"
        )

    def place(self, token: str) -> str:
        return _e(self.names.place(token, self.lang))

    def holiday(self, iso: str, fallback: str) -> str:
        names = self.holiday_names.get(iso[:10]) or {}
        return names.get(self.lang) or names.get(DEFAULT_LANG) or fallback

    def route(self, trip: dict[str, Any]) -> str:
        out, ret = trip["outbound"], trip["return"]
        stops = [out["from"], out["to"]]
        if ret["from"] != out["to"]:
            stops.append(ret["from"])
        stops.append(ret["to"])
        return " → ".join(self.short(code) for code in stops)

    def money(self, amount: float, currency: str) -> str:
        return _e(self.t.money(amount, currency))

    def dates(self, trip: dict[str, Any]) -> str:
        t = self.t
        return f"{_e(t.day(_day(trip['start'])))} → {_e(t.day(_day(trip['end'])))}"

    # -- trip card -----------------------------------------------------------------

    def leave_reason(self, day: dict[str, Any]) -> str:
        kind, params = day.get("kind"), day.get("params") or {}
        if kind in ("departure", "return") and params:
            return self.t.t(f"leave.{kind}", **params)
        if kind == "away":
            return self.t.t("leave.away")
        return str(day["reason"])

    def timeline(self, trip: dict[str, Any]) -> str:
        """One cell per day from departure to return, colored by what the day costs."""
        t = self.t
        leave = trip["leave"]
        start, end = _day(trip["outbound"]["departure"]), _day(trip["return"]["arrival"])
        free = {d["date"]: d for d in leave["free_days"]}
        taken = {d["date"]: d for d in leave["leave_days"]}
        cells = []
        day = start
        while day <= end:
            iso = day.isoformat()
            label = t.day(day)
            if iso in free:
                entry = free[iso]
                kind = entry.get("kind") or _legacy_kind(entry["reason"])
                if kind == "holiday":
                    name = self.holiday(iso, entry["reason"].removeprefix("holiday: "))
                    tip = t.t("day.holiday", day=label, name=name)
                elif kind == "dayoff":
                    tip = t.t("day.dayoff", day=label)
                else:
                    kind = "weekend"
                    tip = t.t("day.weekend", day=label, name=t.weekday(day, long=True))
            elif iso in taken:
                kind = "leave"
                tip = t.t("day.leave", day=label, reason=self.leave_reason(taken[iso]))
            elif day == start:
                kind = "free"
                tip = t.t("day.free_out", day=label, time=_time(trip["outbound"]["departure"]))
            else:
                kind = "free"
                tip = t.t("day.free_back", day=label, time=_time(trip["return"]["arrival"]))
            marks = []
            if day == start:
                marks.append("dep")
            if day == end:
                marks.append("ret")
            classes = " ".join(["day", kind, *marks])
            cells.append(
                f'<li class="{classes}" title="{_e(tip)}">'
                f'<span class="wd">{_e(t.weekday(day))}</span>'
                f'<span class="dn">{day.day}</span></li>'
            )
            day += timedelta(days=1)
        days = t.count("days", len(cells))
        used = leave["total"]
        caption = (
            t.t("trip.timeline", leave=t.count("leave_days", used), days=days)
            if used
            else t.t("trip.timeline_none", days=days)
        )
        return (
            f'<div class="timeline"><ol class="days" aria-label="{_e(caption)}">'
            + "".join(cells)
            + f'</ol><p class="caption">{_e(caption)}</p></div>'
        )

    def leg(self, leg: dict[str, Any], title: str, transfer_note: str = "") -> str:
        t = self.t
        dep, arr = leg["departure"], leg["arrival"]
        plus = (_day(arr) - _day(dep)).days
        arrive = _time(arr) + (f"<sup>+{plus}</sup>" if plus else "")
        segments = leg.get("segments") or []
        via = [s["to"] for s in segments[:-1]]
        if leg["stops"] == 0:
            stops = _e(t.t("trip.nonstop"))
        else:
            count = _e(t.count("stops", leg["stops"]))
            stops = (
                self.h("trip.via", stops=count, airports=", ".join(self.short(v) for v in via))
                if via
                else count
            )
        parts = [_e(p) for p in (leg.get("airline"), leg.get("flights")) if p]
        details = " · ".join([*parts, stops, _e(t.duration(leg["duration_min"]))])
        return (
            f'<section class="leg"><h4>{_e(title)} <span class="leg-price">'
            f"{self.money(leg['price'], leg['currency'])}</span></h4>"
            f'<p class="times"><b>{_time(dep)}</b> <span class="arrow">→</span> <b>{arrive}</b></p>'
            f'<p class="places">{self.full(leg["from"])} <span class="arrow">→</span> '
            f"{self.full(leg['to'])}</p>"
            f'<p class="meta">{_e(t.day(_day(dep)))} · {details}</p>'
            f"{transfer_note}"
            f"{_link(leg.get('booking_url'), t.t('trip.book'))}</section>"
        )

    def access_text(self, access: dict[str, Any], currency: str) -> str:
        approx = "~" if access["estimated"] else ""
        return (
            f"{self.short(access['airport'])} {approx}{self.money(access['cost'], currency)} / "
            f"{approx}{_e(self.t.duration(access['minutes']))}"
        )

    def costs(self, trip: dict[str, Any]) -> str:
        t = self.t
        cur = trip["currency"]
        out_access, ret_access = trip["access"]
        access_cost = t.money(trip["access_cost"], cur)
        if out_access["estimated"] or ret_access["estimated"]:
            access_cost = t.t("trip.estimate", amount=access_cost)
        rows = [
            (t.t("trip.flights"), t.money(trip["flight_price"], cur)),
            (t.t("trip.access"), access_cost),
        ]
        if trip["destination_transfer"]:
            amount = t.money(trip["transfer_cost"], cur)
            rows.append((t.t("trip.transfer"), t.t("trip.estimate", amount=amount)))
        cells = "".join(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in rows)
        access = self.h(
            "trip.access_line",
            out=self.access_text(out_access, cur),
            back=self.access_text(ret_access, cur),
        )
        return f'<dl class="costs">{cells}</dl><p class="access">{access}</p>'

    def transfer_note(self, trip: dict[str, Any]) -> str:
        transfer = trip["destination_transfer"]
        if not transfer:
            return ""
        t = self.t
        text = self.h(
            "trip.transfer_line",
            **{
                "from": self.full(transfer["from"]),
                "to": self.full(transfer["to"]),
                "km": _e(t.km(transfer["estimated_road_km"])),
                "time": _e(t.duration(transfer["estimated_minutes"])),
                "cost": self.money(transfer["estimated_cost"], trip["currency"]),
            },
        )
        return f'<p class="transfer">{text}</p>'

    def alternatives(self, trip: dict[str, Any]) -> str:
        if not trip["alternatives"]:
            return ""
        t = self.t
        items = []
        for alt in trip["alternatives"]:
            out, ret = alt["outbound"], alt["return"]
            head = self.h(
                "trip.alternative",
                price=self.money(alt["price"], alt["currency"]),
                leave=_e(t.count("leave_days", alt["leave"]["total"])),
            )
            items.append(
                f"<li><b>{head}</b>: "
                f"{_time(out['departure'])} {self.short(out['from'])} → {self.short(out['to'])} "
                f"{_link(out.get('booking_url'), t.t('trip.alt_outbound'))} · "
                f"{_time(ret['departure'])} {self.short(ret['from'])} → {self.short(ret['to'])} "
                f"{_link(ret.get('booking_url'), t.t('trip.alt_return'))}</li>"
            )
        return f'<ul class="alternatives">{"".join(items)}</ul>'

    def trip_card(self, rank: int, trip: dict[str, Any]) -> str:
        t = self.t
        out, ret = trip["outbound"], trip["return"]
        cur = trip["currency"]
        homes = " ".join(sorted({out["from"], ret["to"]}))
        dests = " ".join(sorted({out["to"], ret["from"]}))
        leave_n = trip["leave"]["total"]
        zero = "" if leave_n else " zero"
        home_transfer = ""
        if trip.get("home_transfer"):
            ht = trip["home_transfer"]
            text = self.h(
                "trip.home_transfer", **{"from": self.short(ht["from"]), "to": self.short(ht["to"])}
            )
            home_transfer = f'<p class="transfer">{text}</p>'
        hours = t.t("trip.hours_there", hours=t.hours(trip["hours_at_destination"]))
        per_24h = t.t("report.per_24h", price=t.money(trip["price_per_24h"], cur))
        route = self.h(
            "trip.route_nights",
            route=self.route(trip),
            nights=_e(t.count("nights", trip["nights"])),
        )
        return f"""
<article class="trip" data-rank="{rank}" data-price="{trip["price"]}" data-leave="{leave_n}"
  data-hours="{trip["hours_at_destination"]}" data-value="{trip["price_per_24h"]}"
  data-start="{_e(trip["start"])}" data-homes="{_e(homes)}" data-dests="{_e(dests)}">
  <header class="trip-head">
    <span class="rank">#{rank}</span>
    <span class="price">{self.money(trip["price"], cur)}</span>
    <div class="when">
      <b>{self.dates(trip)}</b>
      <span>{route}</span>
    </div>
    <ul class="badges">
      <li class="badge leave-badge{zero}">{_e(t.count("leave_days", leave_n))}</li>
      <li class="badge">{_e(hours)}</li>
      <li class="badge">{_e(per_24h)}</li>
    </ul>
  </header>
  {self.timeline(trip)}
  <div class="legs">
    {self.leg(out, t.t("trip.outbound"))}
    {self.leg(ret, t.t("trip.return"), self.transfer_note(trip))}
  </div>
  {home_transfer}
  {self.costs(trip)}
  {self.alternatives(trip)}
</article>"""

    # -- page sections --------------------------------------------------------------

    def region(self) -> str:
        region = self.payload["plan"].get("holiday_region")
        if not region:
            return self.t.t("report.holidays_none")
        country, _, state = region.partition("-")
        name = self.names.country(country, self.lang)
        return self.t.t("report.holiday_region", country=name, state=state) if state else name

    def window(self) -> str:
        query = self.payload["query"]
        first, last = _day(query["start"]), _day(query["end"])
        return self.t.t("format.range", first=self.t.day(first), last=self.t.day_year(last))

    def notes(self) -> list[str]:
        plan, t = self.payload["plan"], self.t
        out: list[str] = []
        hint_dates = plan.get("holiday_hint_dates")
        if hint_dates is not None:
            if not hint_dates:
                out.append(t.t("hint.no_holidays"))
            else:
                days = [_day(d) for d in hint_dates]
                names = t.join(list(dict.fromkeys(self.holiday(d, d) for d in hint_dates)))
                when = t.day_range(days[0], days[-1])
                if days[0].year != _day(self.payload["query"]["start"]).year:
                    when += f" {days[0].year}"
                out.append(t.t("hint.no_holidays_nearest", names=names, when=when))
        elif plan.get("holiday_hint"):
            out.append(plan["holiday_hint"])
        items = plan.get("note_items")
        if items is None:
            out += [n for n in plan.get("notes", []) if n != plan.get("holiday_hint")]
            return out
        for item in items:
            params = dict(item.get("params") or {})
            if "country" in params:
                params["country"] = self.names.country(params["country"], self.lang)
            if "place" in params:
                params["place"] = self.names.place(params["place"], self.lang)
            if "date" in params:
                params["date"] = t.day_year(_day(params["date"]))
            out.append(t.t(f"note.{item['key']}", **params))
        return out

    def header(self) -> str:
        t, query, plan = self.t, self.payload["query"], self.payload["plan"]
        homes = plan["home_airports"]
        extra = [h for h in homes if h not in query["origins"]]
        home_text = t.join([self.full(c) for c in query["origins"]])
        if extra:
            home_text = self.h(
                "report.from_radius",
                homes=home_text,
                extra=t.join([self.short(c) for c in extra]),
                km=t.number(query["home_radius_km"]),
            )
        dest_text = t.join([self.place(c) for c in query["destinations"]])
        n_dest = len(plan["destination_airports"])
        facts = [
            (t.t("report.from"), home_text),
            (
                t.t("report.to"),
                self.h(
                    "report.to_value", dests=dest_text, airports=_e(t.count("airports", n_dest))
                ),
            ),
            (t.t("report.departing"), _e(self.window())),
            (
                t.t("report.budget"),
                _e(
                    t.t(
                        "report.budget_value",
                        leave=t.count("leave_days", query["leave"]),
                        min=query["min_nights"],
                        max=query["max_nights"],
                    )
                ),
            ),
            (t.t("report.holidays"), _e(self.region())),
            (
                t.t("report.workdays"),
                _e(
                    t.t(
                        "report.workdays_value",
                        work_end=query["work_end"][:5],
                        checkin=query["checkin_buffer_min"],
                        arrive=query["arrive_before"][:5],
                        earliest=query["earliest_start"][:5],
                    )
                ),
            ),
        ]
        fact_html = "".join(f"<div><dt>{_e(k)}</dt><dd>{v}</dd></div>" for k, v in facts)

        holidays = plan.get("weekday_holidays") or []
        if holidays:
            chips = "".join(
                f'<li class="chip holiday-chip">{_e(t.day(_day(h["date"])))} · '
                f"{_e(self.holiday(h['date'], h['name']))}</li>"
                for h in holidays
            )
            label = _e(t.t("report.weekday_holidays"))
            holiday_html = f'<ul class="chips" aria-label="{label}">{chips}</ul>'
        else:
            holiday_html = ""
        note_html = "".join(f'<p class="note">{_e(n)}</p>' for n in self.notes())

        currency = query["currency"]
        access_rows = "".join(
            f"<tr><td>{self.full(code)}</td><td>{'~' if a['estimated'] else ''}"
            f"{self.money(a['cost'], currency)}</td><td>{'~' if a['estimated'] else ''}"
            f"{_e(t.duration(a['minutes']))}</td></tr>"
            for code, a in plan["home_access"].items()
        )
        anchor = plan.get("access_estimated_from")
        summary = _e(t.t("report.access_summary"))
        if anchor:
            note = t.t("report.access_estimated", airport=self.names.short(anchor, self.lang))
            summary += f" ({_e(note)})"
        access_html = (
            f'<details class="access-table"><summary>{summary}</summary><table><thead><tr>'
            f"<th>{_e(t.t('report.access_airport'))}</th><th>{_e(t.t('report.access_cost'))}</th>"
            f"<th>{_e(t.t('report.access_time'))}</th></tr>"
            f"</thead><tbody>{access_rows}</tbody></table></details>"
            if access_rows
            else ""
        )
        heading = self.h(
            "report.heading",
            homes=t.join([_e(self.names.city(c, self.lang)) for c in query["origins"]]),
            dests=dest_text,
        )
        return f"""
<header class="page-head">
  <h1>bridgeday <span>{heading}</span></h1>
  <dl class="facts">{fact_html}</dl>
  {holiday_html}
  {note_html}
  {access_html}
</header>"""

    def summary(self) -> str:
        t = self.t
        leave = self.payload["query"]["leave"]
        best = self.payload["best_by_leave_days"]
        checks = self.payload.get("leave_days_checked", {})
        tiles = []
        for n in range(leave + 1):
            trip = best.get(str(n))
            title = _e(t.t("report.best_with", leave=t.count("leave_days", n)))
            if trip:
                body = (
                    f'<span class="tile-price">{self.money(trip["price"], trip["currency"])}</span>'
                    f"<span>{self.dates(trip)}</span>"
                    f"<span>{self.route(trip)}</span>"
                )
                tiles.append(f'<li class="tile"><h3>{title}</h3>{body}</li>')
            else:
                status = _e(self.status(checks.get(str(n)) or {}))
                tiles.append(f'<li class="tile empty"><h3>{title}</h3><span>{status}</span></li>')
        value = self.payload.get("best_value")
        if value:
            per = t.t("report.per_24h", price=t.money(value["price_per_24h"], value["currency"]))
            hours_for = t.t(
                "report.hours_for",
                hours=t.hours(value["hours_at_destination"]),
                price=t.money(value["price"], value["currency"]),
            )
            tiles.append(
                f'<li class="tile value"><h3>{_e(t.t("report.best_value"))}</h3>'
                f'<span class="tile-price">{_e(per)}</span>'
                f"<span>{_e(hours_for)}</span>"
                f"<span>{self.dates(value)} · {self.route(value)}</span></li>"
            )
        label = _e(t.t("report.summary"))
        return (
            f'<section class="summary" aria-label="{label}">'
            f'<ul class="tiles">{"".join(tiles)}</ul></section>'
        )

    def status(self, check: dict[str, Any]) -> str:
        t = self.t
        key, params = check.get("status_key"), dict(check.get("status_params") or {})
        if key is None:
            return str(check.get("status") or t.t("status.nothing_found"))
        if key == "cheaper_fewer":
            return t.t(
                "status.cheaper_fewer",
                days=t.count("leave_days", params["days"]),
                price=t.money(params["price"], params["currency"]),
            )
        if key == "not_fully":
            return t.t("status.not_fully", count=t.count("candidates", params["count"]))
        return t.t(f"status.{key}")

    def controls(self) -> str:
        t = self.t
        trips = self.payload["results"]
        leave = self.payload["query"]["leave"]
        homes = sorted({x["outbound"]["from"] for x in trips} | {x["return"]["to"] for x in trips})
        dests = sorted({x["outbound"]["to"] for x in trips} | {x["return"]["from"] for x in trips})
        any_opt = f'<option value="">{_e(t.t("filter.any"))}</option>'

        def options(values: list[str]) -> str:
            return "".join(f'<option value="{_e(v)}">{self.full(v)}</option>' for v in values)

        leave_opts = "".join(
            f'<option value="{n}">{_e(t.t("filter.at_most", days=t.count("days", n)))}</option>'
            for n in range(leave + 1)
        )
        sorts = "".join(
            f'<option value="{k}">{_e(t.t(f"sort.{k}"))}</option>'
            for k in ("price", "value", "leave", "hours", "date")
        )
        any_text = _e(t.t("filter.any"))
        all_tpl = _e(t.t("filter.all", trips="{trips}"))
        some_tpl = _e(t.t("filter.some", shown="{shown}", trips="{trips}"))
        one = _e(t.t("count.trips.one"))
        other = _e(t.t("count.trips.other"))
        return f"""
<form class="controls js-only filters" onsubmit="return false">
  <label>{_e(t.t("filter.max_price"))}
    <input name="maxprice" type="number" min="0" step="5" placeholder="{any_text}"></label>
  <label>{_e(t.t("filter.leave"))} <select name="leave">{any_opt}{leave_opts}</select></label>
  <label>{_e(t.t("filter.min_hours"))}
    <input name="minhours" type="number" min="0" step="6" placeholder="{any_text}"></label>
  <label>{_e(t.t("filter.home"))} <select name="home">{any_opt}{options(homes)}</select></label>
  <label>{_e(t.t("filter.dest"))} <select name="dest">{any_opt}{options(dests)}</select></label>
  <label>{_e(t.t("filter.sort"))} <select name="sort">{sorts}</select></label>
  <button type="reset">{_e(t.t("filter.reset"))}</button>
  <output class="count" aria-live="polite" data-all="{all_tpl}" data-some="{some_tpl}"
    data-one="{one}" data-other="{other}"></output>
</form>"""

    def legend(self) -> str:
        t = self.t
        items = "".join(
            f'<li><span class="swatch {kind}"></span>{_e(t.t(f"report.legend_{kind}"))}</li>'
            for kind in ("weekend", "holiday", "free", "leave", "dayoff")
        )
        return f'<ul class="legend" aria-label="{_e(t.t("report.legend"))}">{items}</ul>'

    def stats(self) -> str:
        s = self.payload["stats"]
        n = self.t.number
        return self.t.t(
            "report.stats",
            calendar=n(s["calendar_queries"]),
            refine=n(s.get("refinement_queries", 0)),
            lookups=n(s["flight_lookups"]),
            sent=n(s["requests_sent"]),
            cached=n(s["cache_hits"]),
            combos=n(s["combinations"]),
        )

    def warnings(self) -> list[str]:
        stats = self.payload["stats"]
        items = stats.get("warning_items")
        if items is None:
            return list(stats.get("warnings", []))
        return [self.t.t(f"warning.{w['key']}", **(w.get("params") or {})) for w in items]

    def title(self) -> str:
        t, query = self.t, self.payload["query"]
        route = (
            t.join([self.names.short(c, self.lang) for c in query["origins"]])
            + " → "
            + t.join([self.names.place(c, self.lang) for c in query["destinations"]])
        )
        return t.t("report.title", route=route, window=self.window())

    def render(self, generated: datetime, version: str, hidden: bool) -> str:
        t = self.t
        trips = self.payload["results"]
        nothing = "" if trips else f'<p class="note">{_e(t.t("report.nothing"))}</p>'
        warnings = "".join(f'<p class="note">⚠ {_e(w)}</p>' for w in self.warnings())
        cards = "".join(self.trip_card(i, trip) for i, trip in enumerate(trips, 1))
        buttons = "".join(
            f'<button type="button" data-set-lang="{code}" lang="{code}"'
            f' aria-pressed="{"true" if code == self.lang else "false"}"'
            f' title="{_e(Translator(code).t("_meta.name"))}">{code.upper()}</button>'
            for code in LANGS
        )
        generated_text = t.t("report.generated", version=version, when=t.timestamp(generated))
        attrs = f'data-lang="{self.lang}" lang="{self.lang}" data-title="{_e(self.title())}"'
        return f"""
<div class="lang-pane" {attrs}{" hidden" if hidden else ""}>
<nav class="langbar js-only" aria-label="{_e(t.t("lang.label"))}">{buttons}</nav>
<main>
{self.header()}
{self.summary() if trips else ""}
{self.controls() if trips else ""}
{self.legend() if trips else ""}
<div class="trips">{cards}</div>
<p class="empty" hidden>{_e(t.t("report.no_match"))}</p>
{nothing}
{warnings}
<footer>
  <p>{_e(t.t("report.disclaimer"))}</p>
  <p>{_e(self.stats())}</p>
  <p>{_e(generated_text)}</p>
</footer>
</main>
</div>"""


def timeline(trip: dict[str, Any], lang: str = DEFAULT_LANG, names: Names | None = None) -> str:
    """The day-by-day timeline of one trip (see :meth:`_Pane.timeline`)."""
    return _Pane({"plan": {}}, Translator(lang), names or default_names()).timeline(trip)


def _legacy_kind(reason: str) -> str:
    """The kind of a free day from a payload written before 1.2 (English reasons only)."""
    if reason.startswith("holiday: "):
        return "holiday"
    if reason == "personal day off":
        return "dayoff"
    return "weekend"


def _asset(name: str) -> str:
    return (files("bridgeday") / "data" / name).read_text(encoding="utf-8")


def csp_hash(text: str) -> str:
    """The ``'sha256-…'`` source that allows exactly this inline script or style."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode()}'"


def inline_assets() -> tuple[str, str]:
    """The report's inline CSS and JavaScript (for a Content-Security-Policy)."""
    return _asset("report.css"), _asset("report.js")


PAGE = Template("""<!DOCTYPE html>
<html lang="$lang" data-lang="$lang" data-explicit="$explicit">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="referrer" content="no-referrer">
<title>$title</title>
<style>$css</style>
</head>
<body>
$panes
<script>$script</script>
</body>
</html>
""")


def render_html(
    payload: dict[str, Any],
    generated: datetime | None = None,
    lang: str | None = None,
    names: Names | None = None,
) -> str:
    """The whole report as one HTML document, in all languages.

    ``lang`` is the language it opens in; without it the reader's last choice
    (remembered in the browser) or English.
    """
    names = names or default_names()
    shown = normalize_lang(lang)
    moment = generated or datetime.now()
    version = str(payload["bridgeday_version"])
    panes = {code: _Pane(payload, Translator(code), names) for code in LANGS}
    css, script = inline_assets()
    return PAGE.substitute(
        lang=shown,
        explicit="1" if lang else "0",
        title=_e(panes[shown].title()),
        css=css,
        panes="".join(
            pane.render(moment, version, hidden=code != shown) for code, pane in panes.items()
        ),
        script=script,
    )
