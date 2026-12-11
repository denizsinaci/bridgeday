"""Self-contained HTML report, built from the same data as ``--format json``.

Everything (CSS, JavaScript, data) is inline: the page works offline, loads
nothing from the network, and links only to Google Flights booking pages.
The trip cards are rendered here, so the report reads fine without
JavaScript; the script only adds filtering and sorting.
"""

from __future__ import annotations

import webbrowser
from datetime import date, datetime, timedelta
from html import escape
from importlib.resources import files
from pathlib import Path
from string import Template
from typing import Any

from bridgeday.calendar import describe_day
from bridgeday.output import duration, money

#: The only external links the report contains.
GOOGLE_FLIGHTS = "https://www.google.com/travel/flights"


def default_report_path(now: datetime | None = None) -> Path:
    """``<user cache dir>/bridgeday/reports/bridgeday-YYYYmmdd-HHMMSS.html``."""
    from platformdirs import user_cache_dir

    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return Path(user_cache_dir("bridgeday")) / "reports" / f"bridgeday-{stamp}.html"


def write_report(payload: dict[str, Any], path: Path | None, open_browser: bool) -> Path:
    """Write the report to ``path`` (default: the cache dir) and optionally open it."""
    target = path or default_report_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(payload), encoding="utf-8")
    if open_browser:
        webbrowser.open(target.resolve().as_uri())
    return target


# -- small helpers -------------------------------------------------------------


def _e(value: object) -> str:
    return escape(str(value), quote=True)


def _day(iso: str) -> date:
    return date.fromisoformat(iso[:10])


def _time(iso: str) -> str:
    return iso[11:16]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _link(url: str | None, label: str) -> str:
    if not url or not url.startswith(GOOGLE_FLIGHTS):
        return ""
    return (
        f'<a class="book" href="{_e(url)}" target="_blank" rel="noopener noreferrer">'
        f"{_e(label)} ↗</a>"
    )


def _route(trip: dict[str, Any]) -> str:
    out, ret = trip["outbound"], trip["return"]
    stops = [out["from"], out["to"]]
    if ret["from"] != out["to"]:
        stops.append(ret["from"])
    stops.append(ret["to"])
    return " → ".join(stops)


# -- trip card -------------------------------------------------------------------


def timeline(trip: dict[str, Any]) -> str:
    """One cell per day from departure to return, colored by what the day costs."""
    leave = trip["leave"]
    start, end = _day(trip["outbound"]["departure"]), _day(trip["return"]["arrival"])
    free = {d["date"]: d["reason"] for d in leave["free_days"]}
    taken = {d["date"]: d["reason"] for d in leave["leave_days"]}
    cells = []
    day = start
    while day <= end:
        iso = day.isoformat()
        label = describe_day(day)
        if iso in free:
            reason = free[iso]
            if reason.startswith("holiday: "):
                kind, tip = "holiday", f"{label} · public holiday: {reason[9:]}"
            elif reason == "personal day off":
                kind, tip = "dayoff", f"{label} · personal day off"
            else:
                kind, tip = "weekend", f"{label} · {reason}"
        elif iso in taken:
            kind, tip = "leave", f"{label} · leave day: {taken[iso]}"
        elif day == start:
            kind = "free"
            flies = _time(trip["outbound"]["departure"])
            tip = f"{label} · workday, no leave: you fly at {flies} after work"
        else:
            kind = "free"
            lands = _time(trip["return"]["arrival"])
            tip = f"{label} · workday, no leave: home before work (lands {lands})"
        marks = []
        if day == start:
            marks.append("dep")
        if day == end:
            marks.append("ret")
        classes = " ".join(["day", kind, *marks])
        cells.append(
            f'<li class="{classes}" title="{_e(tip)}">'
            f'<span class="wd">{label[:2]}</span><span class="dn">{day.day}</span></li>'
        )
        day += timedelta(days=1)
    days = len(cells)
    used = leave["total"]
    caption = (
        f"{_plural(used, 'leave day')} → {_plural(days, 'day')} away"
        if used
        else f"No leave days → {_plural(days, 'day')} away"
    )
    return (
        f'<div class="timeline"><ol class="days" aria-label="{_e(caption)}">'
        + "".join(cells)
        + f'</ol><p class="caption">{_e(caption)}</p></div>'
    )


def _leg(leg: dict[str, Any], title: str, transfer_note: str = "") -> str:
    dep, arr = leg["departure"], leg["arrival"]
    plus = (_day(arr) - _day(dep)).days
    arrive = _time(arr) + (f"<sup>+{plus}</sup>" if plus else "")
    segments = leg.get("segments") or []
    via = [s["to"] for s in segments[:-1]]
    if leg["stops"] == 0:
        stops = "nonstop"
    else:
        stops = _plural(leg["stops"], "stop") + (f" via {', '.join(via)}" if via else "")
    details = " · ".join(
        _e(part)
        for part in (leg.get("airline"), leg.get("flights"), stops, duration(leg["duration_min"]))
        if part
    )
    return (
        f'<section class="leg"><h4>{_e(title)} <span class="leg-price">'
        f"{_e(money(leg['price'], leg['currency']))}</span></h4>"
        f'<p class="times"><b>{_time(dep)}</b> {_e(leg["from"])} '
        f'<span class="arrow">→</span> <b>{arrive}</b> {_e(leg["to"])}</p>'
        f'<p class="meta">{describe_day(_day(dep))} · {details}</p>'
        f"{transfer_note}"
        f"{_link(leg.get('booking_url'), 'Google Flights')}</section>"
    )


def _access_text(access: dict[str, Any], currency: str) -> str:
    approx = "~" if access["estimated"] else ""
    return (
        f"{_e(access['airport'])} {approx}{_e(money(access['cost'], currency))} / "
        f"{approx}{_e(duration(access['minutes']))}"
    )


def _costs(trip: dict[str, Any]) -> str:
    cur = trip["currency"]
    out_access, ret_access = trip["access"]
    rows = [
        ("Flights", money(trip["flight_price"], cur)),
        (
            "Home access",
            f"{money(trip['access_cost'], cur)}"
            f"{' (estimate)' if out_access['estimated'] or ret_access['estimated'] else ''}",
        ),
    ]
    if trip["destination_transfer"]:
        rows.append(("Ground transfer", f"{money(trip['transfer_cost'], cur)} (estimate)"))
    cells = "".join(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in rows)
    access = (
        f'<p class="access">To the airport: {_access_text(out_access, cur)} · '
        f"home again: {_access_text(ret_access, cur)}</p>"
    )
    return f'<dl class="costs">{cells}</dl>{access}'


def _transfer_note(trip: dict[str, Any]) -> str:
    transfer = trip["destination_transfer"]
    if not transfer:
        return ""
    return (
        f'<p class="transfer">Ground transfer {_e(transfer["from"])} → {_e(transfer["to"])}: '
        f"~{transfer['estimated_road_km']} km, ~{_e(duration(transfer['estimated_minutes']))}, "
        f"~{_e(money(transfer['estimated_cost'], trip['currency']))} (by car, estimated)</p>"
    )


def _alternatives(trip: dict[str, Any]) -> str:
    if not trip["alternatives"]:
        return ""
    items = []
    for alt in trip["alternatives"]:
        out, ret = alt["outbound"], alt["return"]
        items.append(
            f"<li><b>or {_e(money(alt['price'], alt['currency']))} with "
            f"{_plural(alt['leave']['total'], 'leave day')}</b>: "
            f"{_time(out['departure'])} {_e(out['from'])} → {_e(out['to'])} "
            f"{_link(out.get('booking_url'), 'outbound')} · "
            f"{_time(ret['departure'])} {_e(ret['from'])} → {_e(ret['to'])} "
            f"{_link(ret.get('booking_url'), 'return')}</li>"
        )
    return f'<ul class="alternatives">{"".join(items)}</ul>'


def trip_card(rank: int, trip: dict[str, Any]) -> str:
    out, ret = trip["outbound"], trip["return"]
    cur = trip["currency"]
    homes = " ".join(sorted({out["from"], ret["to"]}))
    dests = " ".join(sorted({out["to"], ret["from"]}))
    leave_n = trip["leave"]["total"]
    zero = "" if leave_n else " zero"
    home_transfer = ""
    if trip.get("home_transfer"):
        ht = trip["home_transfer"]
        home_transfer = (
            f'<p class="transfer">Back home from {_e(ht["from"])} instead of {_e(ht["to"])}</p>'
        )
    return f"""
<article class="trip" data-rank="{rank}" data-price="{trip["price"]}" data-leave="{leave_n}"
  data-hours="{trip["hours_at_destination"]}" data-value="{trip["price_per_24h"]}"
  data-start="{_e(trip["start"])}" data-homes="{_e(homes)}" data-dests="{_e(dests)}">
  <header class="trip-head">
    <span class="rank">#{rank}</span>
    <span class="price">{_e(money(trip["price"], cur))}</span>
    <div class="when">
      <b>{describe_day(_day(trip["start"]))} → {describe_day(_day(trip["end"]))}</b>
      <span>{_e(_route(trip))} · {_plural(trip["nights"], "night")}</span>
    </div>
    <ul class="badges">
      <li class="badge leave-badge{zero}">{_plural(leave_n, "leave day")}</li>
      <li class="badge">{trip["hours_at_destination"]:.0f} h there</li>
      <li class="badge">{_e(money(trip["price_per_24h"], cur))} / 24 h</li>
    </ul>
  </header>
  {timeline(trip)}
  <div class="legs">
    {_leg(out, "Outbound")}
    {_leg(ret, "Return", _transfer_note(trip))}
  </div>
  {home_transfer}
  {_costs(trip)}
  {_alternatives(trip)}
</article>"""


# -- page sections ------------------------------------------------------------------


def _header(payload: dict[str, Any]) -> str:
    query, plan = payload["query"], payload["plan"]
    homes = plan["home_airports"]
    extra = [h for h in homes if h not in query["origins"]]
    home_text = ", ".join(query["origins"])
    if extra:
        home_text += f" (+ {', '.join(extra)} within {query['home_radius_km']:.0f} km)"
    dest_text = ", ".join(query["destinations"])
    n_dest = len(plan["destination_airports"])
    window = f"{describe_day(_day(query['start']))} – {describe_day(_day(query['end']))}"
    region = plan.get("holiday_region") or "—"
    facts = [
        ("From", home_text),
        ("To", f"{dest_text} ({_plural(n_dest, 'airport')})"),
        ("Departing", f"{window} {query['start'][:4]}"),
        (
            "Budget",
            f"up to {_plural(query['leave'], 'leave day')} · "
            f"{query['min_nights']}–{query['max_nights']} nights",
        ),
        ("Holidays", region),
        (
            "Workdays",
            f"work ends {query['work_end'][:5]}, {query['checkin_buffer_min']} min check-in · "
            f"home by {query['arrive_before'][:5]} · leave home from {query['earliest_start'][:5]}",
        ),
    ]
    fact_html = "".join(f"<div><dt>{_e(k)}</dt><dd>{_e(v)}</dd></div>" for k, v in facts)

    holidays = plan.get("weekday_holidays") or []
    if holidays:
        chips = "".join(
            f'<li class="chip holiday-chip">{describe_day(_day(h["date"]))} · {_e(h["name"])}</li>'
            for h in holidays
        )
        holiday_html = f'<ul class="chips" aria-label="Weekday holidays">{chips}</ul>'
    else:
        holiday_html = ""
    hint = plan.get("holiday_hint")
    notes = [n for n in plan.get("notes", []) if n != hint]
    note_html = "".join(f'<p class="note">{_e(n)}</p>' for n in ([hint] if hint else []) + notes)

    currency = query["currency"]
    access_rows = "".join(
        f"<tr><td>{_e(code)}</td><td>{'~' if a['estimated'] else ''}"
        f"{_e(money(a['cost'], currency))}</td><td>{'~' if a['estimated'] else ''}"
        f"{_e(duration(a['minutes']))}</td></tr>"
        for code, a in plan["home_access"].items()
    )
    anchor = plan.get("access_estimated_from")
    access_html = (
        '<details class="access-table"><summary>Getting to the home airports, each way'
        + (f" (~ = estimated from the distance to {_e(anchor)})" if anchor else "")
        + "</summary><table><thead><tr><th>Airport</th><th>Cost</th><th>Time</th></tr>"
        f"</thead><tbody>{access_rows}</tbody></table></details>"
        if access_rows
        else ""
    )
    return f"""
<header class="page-head">
  <h1>bridgeday <span>getaways from {_e(", ".join(query["origins"]))} to {_e(dest_text)}</span></h1>
  <dl class="facts">{fact_html}</dl>
  {holiday_html}
  {note_html}
  {access_html}
</header>"""


def _summary(payload: dict[str, Any]) -> str:
    leave = payload["query"]["leave"]
    best = payload["best_by_leave_days"]
    checks = payload.get("leave_days_checked", {})
    tiles = []
    for n in range(leave + 1):
        trip = best.get(str(n))
        title = f"Best with {_plural(n, 'leave day')}"
        if trip:
            body = (
                f'<span class="tile-price">{_e(money(trip["price"], trip["currency"]))}</span>'
                f"<span>{_dates(trip)}</span>"
                f"<span>{_e(_route(trip))}</span>"
            )
            tiles.append(f'<li class="tile"><h3>{_e(title)}</h3>{body}</li>')
        else:
            status = (checks.get(str(n)) or {}).get("status") or "nothing found"
            tiles.append(
                f'<li class="tile empty"><h3>{_e(title)}</h3><span>{_e(status)}</span></li>'
            )
    value = payload.get("best_value")
    if value:
        tiles.append(
            '<li class="tile value"><h3>Best value</h3>'
            f'<span class="tile-price">{_e(money(value["price_per_24h"], value["currency"]))}'
            " / 24 h</span>"
            f"<span>{value['hours_at_destination']:.0f} h there for "
            f"{_e(money(value['price'], value['currency']))}</span>"
            f"<span>{describe_day(_day(value['start']))} → {describe_day(_day(value['end']))} · "
            f"{_e(_route(value))}</span></li>"
        )
    tiles_html = "".join(tiles)
    return f'<section class="summary" aria-label="Summary"><ul class="tiles">{tiles_html}</ul>' + (
        "</section>"
    )


ANY = '<option value="">any</option>'


def _dates(trip: dict[str, Any]) -> str:
    return f"{describe_day(_day(trip['start']))} → {describe_day(_day(trip['end']))}"


def _controls(trips: list[dict[str, Any]], leave: int) -> str:
    homes = sorted({t["outbound"]["from"] for t in trips} | {t["return"]["to"] for t in trips})
    dests = sorted({t["outbound"]["to"] for t in trips} | {t["return"]["from"] for t in trips})

    def options(values: list[str]) -> str:
        return "".join(f'<option value="{_e(v)}">{_e(v)}</option>' for v in values)

    leave_opts = "".join(
        f'<option value="{n}">at most {_plural(n, "day")}</option>' for n in range(leave + 1)
    )
    return f"""
<form id="filters" class="controls js-only" onsubmit="return false">
  <label>Max price
    <input name="maxprice" type="number" min="0" step="5" placeholder="any"></label>
  <label>Leave <select name="leave">{ANY}{leave_opts}</select></label>
  <label>Min hours there
    <input name="minhours" type="number" min="0" step="6" placeholder="any"></label>
  <label>Home airport <select name="home">{ANY}{options(homes)}</select></label>
  <label>Destination <select name="dest">{ANY}{options(dests)}</select></label>
  <label>Sort by <select name="sort">
    <option value="price">price</option>
    <option value="value">price per 24 h there</option>
    <option value="leave">fewest leave days</option>
    <option value="hours">most hours there</option>
    <option value="date">departure date</option>
  </select></label>
  <button type="reset">Reset</button>
  <output id="count" aria-live="polite"></output>
</form>"""


LEGEND = """
<ul class="legend" aria-label="Timeline colours">
  <li><span class="swatch weekend"></span>weekend</li>
  <li><span class="swatch holiday"></span>public holiday</li>
  <li><span class="swatch free"></span>workday, no leave needed
    (evening flight out or early flight back)</li>
  <li><span class="swatch leave"></span>leave day</li>
  <li><span class="swatch dayoff"></span>personal day off</li>
</ul>"""


def _asset(name: str) -> str:
    return (files("bridgeday") / "data" / name).read_text(encoding="utf-8")


PAGE = Template("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="referrer" content="no-referrer">
<title>$title</title>
<style>$css</style>
</head>
<body>
<main>
$header
$summary
$controls
$legend
<div id="trips">$cards</div>
<p id="empty" hidden>No trips match these filters.</p>
$nothing
<footer>
  <p>$disclaimer</p>
  <p>$stats</p>
  <p>Generated by bridgeday $version on $generated.</p>
</footer>
</main>
<script>$script</script>
</body>
</html>
""")


def render_html(payload: dict[str, Any], generated: datetime | None = None) -> str:
    """The whole report as one HTML document."""
    trips = payload["results"]
    query = payload["query"]
    title = (
        f"bridgeday · {', '.join(query['origins'])} → {', '.join(query['destinations'])} · "
        f"{query['start']} – {query['end']}"
    )
    nothing = (
        ""
        if trips
        else '<p class="note">No trips found that fit the leave budget. Try more leave days, '
        "a longer window, more destinations, or --max-stops 2.</p>"
    )
    return PAGE.substitute(
        title=_e(title),
        css=_asset("report.css"),
        header=_header(payload),
        summary=_summary(payload) if trips else "",
        controls=_controls(trips, query["leave"]) if trips else "",
        legend=LEGEND if trips else "",
        cards="".join(trip_card(i, t) for i, t in enumerate(trips, 1)),
        nothing=nothing,
        disclaimer=_e(payload["disclaimer"]),
        stats=_e(payload["stats"].get("summary", "")),
        version=_e(payload["bridgeday_version"]),
        generated=_e((generated or datetime.now()).strftime("%d %b %Y, %H:%M")),
        script=_asset("report.js"),
    )
