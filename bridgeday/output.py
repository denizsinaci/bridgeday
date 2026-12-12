"""Rendering of search results: Rich table, JSON and CSV."""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from typing import Any

from rich.console import Console, Group
from rich.table import Table
from rich.text import Text

from bridgeday import __version__
from bridgeday.airports import AirportDB
from bridgeday.calendar import LeaveRules, describe_day, holiday_names
from bridgeday.config import SearchConfig
from bridgeday.models import HomeAccess, Leg, Trip
from bridgeday.names import Names
from bridgeday.search import SearchPlan, SearchResult

DISCLAIMER = (
    "Not affiliated with Google. Data comes from Google Flights through the unofficial fli "
    "library and may be incomplete or outdated. Prices are per the search, exclude bags, and "
    "open-jaw trips are two separate one-way tickets with no connection protection. "
    "Verify everything before booking."
)

_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF ", "JPY": "¥"}


def money(amount: float, currency: str) -> str:
    symbol = _SYMBOLS.get(currency.upper())
    value = f"{amount:,.0f}" if amount >= 100 or float(amount).is_integer() else f"{amount:,.2f}"
    return f"{symbol}{value}" if symbol else f"{value} {currency}"


def _stops(leg: Leg) -> str:
    return "direct" if leg.stops == 0 else f"{leg.stops} stop" + ("s" if leg.stops > 1 else "")


def _place(code: str, names: Names | None) -> str:
    """``Milan (BGY)`` with ``names``, else the bare code."""
    return names.short(code) if names else code


def _leg_cell(leg: Leg, show_date: bool, names: Names | None = None) -> Text:
    when = f"{describe_day(leg.departure.date())} " if show_date else ""
    arrival_day = ""
    days = (leg.arrival.date() - leg.departure.date()).days
    if days:
        arrival_day = f" (+{days})"
    text = Text()
    text.append(
        f"{when}{leg.departure:%H:%M} {_place(leg.origin, names)}\n"
        f"→ {leg.arrival:%H:%M}{arrival_day} {_place(leg.destination, names)}",
        style="bold",
    )
    text.append("\n")
    flights = leg.flight_codes or "?"
    if leg.booking_url:
        text.append(flights, style=f"link {leg.booking_url}")
    else:
        text.append(flights)
    text.append(f" {leg.airline} · {_stops(leg)} · {money(leg.price, leg.currency)}", style="dim")
    return text


def _leave_cell(trip: Trip) -> Text:
    total = trip.leave.total
    text = Text(f"{total} day" + ("" if total == 1 else "s"), style="bold")
    if trip.leave.leave_days:
        days = ", ".join(f"{describe_day(d.day)[:3]} {d.day.day}" for d in trip.leave.leave_days)
        text.append(f"\n{days}", style="dim")
    for alt in trip.alternatives:
        if alt.price > 2 * trip.price:
            continue  # still listed in JSON output; too pricey to be worth a table line
        n = alt.leave.total
        text.append(
            f"\nor {money(alt.price, alt.currency)} with {n} day" + ("" if n == 1 else "s"),
            style="green",
        )
    return text


def _when_cell(trip: Trip) -> Text:
    text = Text(f"{describe_day(trip.start)} → {describe_day(trip.end)}", style="bold")
    extras = [f"{trip.nights} night" + ("" if trip.nights == 1 else "s")]
    holidays = [
        f.reason.removeprefix("holiday: ")
        for f in trip.leave.free_days
        if f.reason.startswith("holiday:")
    ]
    if holidays:
        extras.append(", ".join(dict.fromkeys(holidays)))
    text.append("\n" + " · ".join(extras), style="dim")
    return text


def _ground_cell(trip: Trip, names: Names | None = None) -> Text:
    if not (trip.destination_transfer or trip.home_transfer):
        return Text("—", style="dim")
    text = Text()
    if trip.destination_transfer:
        t = trip.destination_transfer
        text.append(
            f"{_place(t.origin, names)} → {_place(t.destination, names)} ~{t.road_km_estimate} km",
            style="bold",
        )
        text.append(
            f"\n~{duration(t.minutes)}, ~{money(t.cost, trip.currency)}",
            style="dim",
        )
    if trip.home_transfer:
        t = trip.home_transfer
        if trip.destination_transfer:
            text.append("\n")
        text.append(
            f"home: {_place(t.origin, names)} → {_place(t.destination, names)}"
            f" ~{t.road_km_estimate} km",
            style="dim",
        )
    return text


def duration(minutes: int) -> str:
    """``20 min``, ``3h15``."""
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours}h{rest:02d}"


def _access_text(access: HomeAccess, currency: str, with_cost: bool = True) -> str:
    mark = "~" if access.estimated else ""
    time_part = f"{mark}{duration(access.minutes)}"
    return f"{mark}{money(access.cost, currency)}/{time_part}" if with_cost else time_part


def _access_cell(trip: Trip, names: Names | None = None) -> Text:
    mark = "~" if trip.access_estimated else ""
    text = Text(f"{mark}{money(trip.access_cost, trip.currency)}", style="bold")
    to_airport, from_airport = trip.access
    out_code, ret_code = trip.outbound.origin, trip.inbound.destination
    if out_code == ret_code and to_airport == from_airport:
        detail = f"{_place(out_code, names)} {_access_text(to_airport, trip.currency, False)}"
    else:
        detail = (
            f"{_place(out_code, names)} {_access_text(to_airport, trip.currency, False)}\n"
            f"{_place(ret_code, names)} {_access_text(from_airport, trip.currency, False)}"
        )
    text.append(f"\n{detail}", style="dim")
    return text


def _hours_cell(trip: Trip) -> Text:
    text = Text(f"{trip.hours_at_destination:.0f} h", style="bold")
    text.append(f"\n{money(round(trip.price_per_24h), trip.currency)}/24 h", style="dim")
    return text


def _segment(text: Text, leg: Leg) -> None:
    label = f"{leg.origin} {leg.departure:%H:%M} → {leg.destination}"
    text.append(label, style=f"link {leg.booking_url}" if leg.booking_url else "")
    if leg.stops:
        text.append(f" ({_stops(leg)})", style="dim")


def _route_cell(trip: Trip) -> Text:
    text = Text()
    _segment(text, trip.outbound)
    text.append(" | ", style="dim")
    _segment(text, trip.inbound)
    if trip.destination_transfer:
        text.append(f" (~{trip.destination_transfer.road_km_estimate} km)", style="dim")
    return text


def compact_lines(trips: list[Trip], width: int) -> list[Text]:
    """The default table as lines of text, fitted to ``width`` columns.

    One line per trip when it fits; otherwise the route goes on its own
    indented line under each trip instead of wrapping. Leave is just the
    count here (the dates are in --wide).
    """
    cells = [
        (
            str(i),
            money(trip.price, trip.currency),
            f"{describe_day(trip.start)} → {describe_day(trip.end)}",
            f"{trip.hours_at_destination:.0f} h",
            str(trip.leave.total),
            _route_cell(trip),
        )
        for i, trip in enumerate(trips, 1)
    ]
    titles = ("#", "Price", "When", "There", "Leave", "Route")
    widths = [max(len(titles[k]), *(len(c[k]) for c in cells)) for k in range(5)]
    right = (True, True, False, True, True)
    gap = "  "

    def fixed(values: tuple[str, ...], styles: tuple[str, ...]) -> Text:
        text = Text()
        for k, (value, style) in enumerate(zip(values, styles, strict=True)):
            if k:
                text.append(gap)
            text.append(value.rjust(widths[k]) if right[k] else value.ljust(widths[k]), style)
        return text

    base = sum(widths) + len(gap) * 4
    route_width = max(len(c[5]) for c in cells)
    one_line = base + len(gap) + route_width <= width
    indent = " " * (widths[0] + len(gap))

    head = fixed(titles[:5], ("bold cyan",) * 5)
    if one_line:
        head.append(gap + titles[5], "bold cyan")
    lines = [
        head,
        Text("─" * min(width, base + (len(gap) + route_width if one_line else 0)), "dim"),
    ]
    for c in cells:
        line = fixed(c[:5], ("dim", "bold green", "", "", "bold"))
        if one_line:
            line.append(gap)
            line.append_text(c[5])
            lines.append(line)
        else:
            lines.append(line)
            lines.append(Text(indent).append_text(c[5]))
    return lines


def trips_table(trips: list[Trip], names: Names | None = None) -> Table:
    """The --wide table: flights, access, hours, transfers and alternatives.

    With ``names``, airports read ``Milan (BGY)`` instead of ``BGY``.
    """
    table = Table(show_lines=True, header_style="bold cyan", expand=False, pad_edge=False)
    table.add_column("#", justify="right", style="dim")
    table.add_column("Price", justify="right", style="bold green", no_wrap=True)
    table.add_column("Access", justify="right", no_wrap=True)
    table.add_column("When", no_wrap=True)
    table.add_column("There", justify="right", no_wrap=True)
    table.add_column("Leave", no_wrap=True)
    table.add_column("Outbound")
    table.add_column("Return")
    table.add_column("Ground")
    for i, trip in enumerate(trips, 1):
        table.add_row(
            str(i),
            money(trip.price, trip.currency),
            _access_cell(trip, names),
            _when_cell(trip),
            _hours_cell(trip),
            _leave_cell(trip),
            _leg_cell(trip.outbound, show_date=False, names=names),
            _leg_cell(trip.inbound, show_date=False, names=names),
            _ground_cell(trip, names),
        )
    return table


def _route(trip: Trip) -> str:
    out, ret = trip.outbound, trip.inbound
    middle = out.destination if out.destination == ret.origin else f"{out.destination}…{ret.origin}"
    end = ret.destination
    return f"{out.origin} → {middle} → {end}"


def _trip_line(trip: Trip) -> str:
    return (
        f"{money(trip.price, trip.currency)} · {describe_day(trip.start)} → "
        f"{describe_day(trip.end)} · {_route(trip)}"
    )


def nearest_holiday_group(config: SearchConfig, rules: LeaveRules) -> list[date]:
    """The weekday holidays nearest to the departure window (none in it), as one group.

    Picks the weekday holiday closest to the window and groups holidays up to
    four days from it (Good Friday and Easter Monday), so the hint names a
    whole long weekend. Empty when the calendar has no weekday holidays at all.
    """
    start, end = config.start, config.end
    outside = [
        d for d in rules.holidays if (d < start or d > end) and d.weekday() in rules.workdays
    ]
    if not outside:
        return []

    def gap(d: date) -> int:
        return (start - d).days if d < start else (d - end).days

    nearest = min(outside, key=gap)
    return sorted(d for d in outside if abs((d - nearest).days) <= 4)


def nearest_holidays_hint(config: SearchConfig, rules: LeaveRules) -> str:
    """``No weekday holidays in this window; nearest: Good Friday, Easter Monday (26–29 Mar)``."""
    start = config.start
    message = "No weekday holidays in this window"
    group = nearest_holiday_group(config, rules)
    if not group:
        return message + "."
    names = ", ".join(dict.fromkeys(rules.holidays[d] for d in group))
    first, last = group[0], group[-1]
    if first == last:
        when = f"{first.day} {first:%b}"
    elif first.month == last.month:
        when = f"{first.day}–{last.day} {last:%b}"
    else:
        when = f"{first.day} {first:%b} – {last.day} {last:%b}"
    if first.year != start.year:
        when += f" {first.year}"
    return f"{message}; nearest: {names} ({when})."


def header(config: SearchConfig, plan: SearchPlan, db: AirportDB, rules: LeaveRules) -> Group:
    extra_homes = [h for h in plan.homes if h not in config.origins]
    home = ", ".join(config.origins)
    if extra_homes:
        home += f" (+ {', '.join(extra_homes)} within {config.home_radius_km:g} km)"
    dests = []
    for token in config.destinations:
        if len(token) == 2:
            count = sum(1 for a in plan.destinations if db.get(a).country == token)
            dests.append(f"{token} ({count} airports)")
        else:
            dests.append(token)
    lines = [
        Text.assemble(("bridgeday ", "bold magenta"), (f"v{__version__}", "dim")),
        Text.assemble(("From ", "dim"), home, ("  to ", "dim"), ", ".join(dests)),
        Text.assemble(
            ("Departing ", "dim"),
            f"{config.start.isoformat()} – {config.end.isoformat()}",
            ("  ·  up to ", "dim"),
            f"{config.leave} leave day" + ("" if config.leave == 1 else "s"),
            ("  ·  ", "dim"),
            f"{config.min_nights}–{config.max_nights} nights"
            + (f", ≥ {config.min_hours:g} h there" if config.min_hours else ""),
            ("  ·  holidays ", "dim"),
            plan.holiday_region or "none",
        ),
    ]
    in_window = [f"{describe_day(d)} {name}" for d, name in weekday_holidays(config, rules)]
    departure_holidays = any(
        config.start <= d <= config.end and d.weekday() in rules.workdays for d in rules.holidays
    )
    if departure_holidays:
        lines.append(Text.assemble(("Weekday holidays: ", "dim"), "; ".join(in_window)))
    else:
        lines.append(Text(nearest_holidays_hint(config, rules), style="yellow"))
    lines.append(
        Text.assemble(
            ("Workday rules: ", "dim"),
            f"work ends {config.work_end:%H:%M}, {config.checkin_buffer_min} min check-in"
            f" · back home by {config.arrive_before:%H:%M}"
            f" · leave home from {config.earliest_start:%H:%M}",
        )
    )
    if plan.access:
        access = ", ".join(
            f"{code} {_access_text(a, config.currency)}" for code, a in plan.access.items()
        )
        label = "Home access, each way"
        if any(a.estimated for a in plan.access.values()):
            label += f" (~ = estimated from distance to {plan.access_anchor})"
        lines.append(Text.assemble((f"{label}: ", "dim"), access))
    home_rule = (
        "return to the departure airport"
        if config.home_ground_km <= 0
        else f"≤ {config.home_ground_km:g} km apart"
    )
    lines.append(
        Text.assemble(
            ("Open-jaw: ", "dim"),
            f"home {home_rule} · destination ≤ {config.dest_ground_km:g} km apart",
        )
    )
    for note in plan.notes:
        lines.append(Text(note, style="yellow"))
    return Group(*lines)


def unfound_status(result: SearchResult, leave: int) -> tuple[str, dict[str, Any]]:
    """Why a leave count has no trip, as a key (``status.<key>``) and parameters.

    ``cheaper_fewer``: ruled out by a cheaper trip with fewer leave days;
    ``nothing_found``: every candidate checked; ``not_checked`` /
    ``not_fully``: the search stopped before checking (all of) them.
    """
    check = result.leave_checks.get(leave)
    fewer = [t for n, t in result.best_by_leave.items() if n < leave]
    best = min(fewer, key=lambda t: t.price, default=None)
    # Unverified candidates estimated at or above a trip with fewer leave days
    # can't beat it, so they don't leave the question open.
    settled = check is None or check.exhaustive
    if best is not None and check is not None and not settled:
        settled = check.cheapest_open is not None and check.cheapest_open >= best.price
    if settled:
        if best is not None:
            return "cheaper_fewer", {
                "days": best.leave.total,
                "price": best.price,
                "currency": best.currency,
            }
        return "nothing_found", {}
    assert check is not None
    if check.verified == 0:
        return "not_checked", {}
    return "not_fully", {"count": check.verified}


def _unfound(result: SearchResult, leave: int, config: SearchConfig) -> str:
    """:func:`unfound_status` as English text for the terminal and JSON."""
    key, params = unfound_status(result, leave)
    if key == "cheaper_fewer":
        days = params["days"]
        return (
            f"nothing cheaper than with {days} day{'' if days == 1 else 's'} "
            f"({money(params['price'], params['currency'])})"
        )
    if key == "not_fully":
        n = params["count"]
        return f"not checked fully (nothing in the {n} candidate{'' if n == 1 else 's'} verified)"
    return key.replace("_", " ")


def summary(result: SearchResult, config: SearchConfig) -> Group:
    lines: list[Text] = []
    for leave in range(config.leave + 1):
        trip = result.best_by_leave.get(leave)
        label = f"Best with {leave} leave day" + ("" if leave == 1 else "s") + ": "
        if trip is None:
            lines.append(Text.assemble((label, "bold"), (_unfound(result, leave, config), "dim")))
        else:
            lines.append(Text.assemble((label, "bold"), _trip_line(trip)))
    if result.best_value:
        t = result.best_value
        lines.append(
            Text.assemble(
                ("Best value: ", "bold"),
                f"{money(t.price_per_24h, t.currency)} per 24 h there · "
                f"{t.hours_at_destination:.0f} h there for {_trip_line(t)} · "
                f"{t.leave.total} leave",
            )
        )
    return Group(*lines)


def stats_line(result: SearchResult) -> Text:
    s = result.stats
    minutes, seconds = divmod(round(s.seconds), 60)
    took = f"{minutes}m{seconds:02d}s" if minutes else f"{seconds}s"
    refine = f"{s.refine_tasks} refinement queries · " if s.refine_tasks else ""
    return Text(
        f"{s.phase1_tasks} calendar queries · {refine}{s.phase3_tasks} flight lookups · "
        f"{s.provider_requests} requests sent, {s.cache_hits} from cache · "
        f"{s.candidates} date/airport combinations · {took}",
        style="dim",
    )


def render_header(
    console: Console, config: SearchConfig, plan: SearchPlan, db: AirportDB, rules: LeaveRules
) -> None:
    """The query summary, printed before the search starts."""
    console.print(header(config, plan, db, rules))
    console.print()


def render_table(
    console: Console,
    result: SearchResult,
    config: SearchConfig,
    db: AirportDB,
    rules: LeaveRules,
    with_header: bool = True,
) -> None:
    if with_header:
        render_header(console, config, result.plan, db, rules)
    if result.plan.refined_airports:
        console.print(
            Text.assemble(
                ("Re-searched one by one: ", "dim"), ", ".join(result.plan.refined_airports)
            )
        )
        console.print()
    if result.trips:
        if config.wide:
            console.print(trips_table(result.trips, Names(db)))
        else:
            for line in compact_lines(result.trips, console.width):
                console.print(line, overflow="ignore", crop=False, no_wrap=True)
            console.print(
                Text(
                    "Prices include home access and destination transfers (estimates: ~). "
                    "--wide shows flights, access, transfers and alternatives.",
                    style="dim",
                )
            )
        console.print()
        console.print(summary(result, config))
    else:
        console.print(Text("No trips found that fit the leave budget.", style="bold yellow"))
        console.print(
            Text(
                "Try more leave days, a longer window, more destinations, or --max-stops 2.",
                style="dim",
            )
        )
    for warning in result.stats.warnings:
        console.print(Text(f"⚠ {warning}", style="yellow"))
    console.print(stats_line(result))
    console.print(Text(DISCLAIMER, style="dim italic"))


# -- machine-readable formats ------------------------------------------------


def _json_default(value: Any) -> Any:
    if isinstance(value, (date,)):
        return value.isoformat()
    if isinstance(value, (set, frozenset, tuple)):
        return sorted(value)
    return str(value)


def weekday_holidays(config: SearchConfig, rules: LeaveRules) -> list[tuple[date, str]]:
    """Public holidays on workdays from the first departure to the last return."""
    return [
        (d, name)
        for d, name in sorted(rules.holidays.items())
        if config.start <= d <= config.return_window_end and d.weekday() in rules.workdays
    ]


def to_payload(
    result: SearchResult, config: SearchConfig, rules: LeaveRules | None = None
) -> dict[str, Any]:
    """The data model behind ``--format json`` and the HTML report.

    With ``rules``, the plan also lists the weekday holidays in the window
    (or a hint naming the nearest ones) and every holiday in the trips' dates.
    """
    payload: dict[str, Any] = {
        "bridgeday_version": __version__,
        "query": config.model_dump(mode="json"),
        "plan": {
            "home_airports": result.plan.homes,
            "destination_airports": result.plan.destinations,
            "outbound_dates": len(result.plan.outbound_dates),
            "return_dates": len(result.plan.return_dates),
            "holiday_region": result.plan.holiday_region,
            "refined_airports": result.plan.refined_airports,
            "home_access": {k: v.to_dict() for k, v in result.plan.access.items()},
            "access_estimated_from": result.plan.access_anchor,
            "notes": result.plan.notes,
            "note_items": result.plan.note_items,
        },
        "results": [t.to_dict() for t in result.trips],
        "best_by_leave_days": {str(k): v.to_dict() for k, v in result.best_by_leave.items()},
        "leave_days_checked": {
            str(k): _leave_check(result, k, config) for k in result.leave_checks
        },
        "best_value": result.best_value.to_dict() if result.best_value else None,
        "stats": {
            "calendar_queries": result.stats.phase1_tasks,
            "calendar_failed": result.stats.phase1_failed,
            "refinement_queries": result.stats.refine_tasks,
            "refinement_failed": result.stats.refine_failed,
            "flight_lookups": result.stats.phase3_tasks,
            "flight_lookups_failed": result.stats.phase3_failed,
            "requests_sent": result.stats.provider_requests,
            "cache_hits": result.stats.cache_hits,
            "combinations": result.stats.candidates,
            "verified_trips": result.stats.verified,
            "seconds": round(result.stats.seconds, 1),
            "warnings": result.stats.warnings,
            "warning_items": result.stats.warning_items,
            "summary": stats_line(result).plain,
        },
        "disclaimer": DISCLAIMER,
    }
    if rules is not None:
        holidays = weekday_holidays(config, rules)
        departure_holidays = any(config.start <= d <= config.end for d, _ in holidays)
        group = [] if departure_holidays else nearest_holiday_group(config, rules)
        plan = payload["plan"]
        plan["weekday_holidays"] = [{"date": d.isoformat(), "name": n} for d, n in holidays]
        plan["holiday_hint"] = None if departure_holidays else nearest_holidays_hint(config, rules)
        plan["holiday_hint_dates"] = None if departure_holidays else [d.isoformat() for d in group]
        # Holiday names in every UI language, for the HTML report and web UI.
        named = {d for d, _ in holidays} | set(group)
        for trip in result.trips + list(result.best_by_leave.values()):
            for variant in (trip, *trip.alternatives):
                named |= {f.day for f in variant.leave.free_days if f.kind == "holiday"}
        if result.best_value:
            named |= {f.day for f in result.best_value.leave.free_days if f.kind == "holiday"}
        from bridgeday.i18n import LANGS

        names = holiday_names(result.plan.holiday_region, named, LANGS)
        plan["holiday_names"] = {
            d.isoformat(): {**{lang: rules.holidays.get(d, "") for lang in LANGS}, **n}
            for d, n in sorted(names.items())
        }
    return payload


def _leave_check(result: SearchResult, leave: int, config: SearchConfig) -> dict[str, Any]:
    check = result.leave_checks[leave]
    entry: dict[str, Any] = {
        "verified_candidates": check.verified,
        "exhaustive": check.exhaustive,
        # What the summary says when this count has no trip.
        "status": None,
        "status_key": None,
        "status_params": {},
    }
    if leave not in result.best_by_leave:
        key, params = unfound_status(result, leave)
        entry.update(status=_unfound(result, leave, config), status_key=key, status_params=params)
    return entry


def to_json(result: SearchResult, config: SearchConfig, rules: LeaveRules | None = None) -> str:
    payload = to_payload(result, config, rules)
    return json.dumps(payload, indent=2, ensure_ascii=False, default=_json_default)


CSV_FIELDS = [
    "rank",
    "price",
    "flight_price",
    "access_cost",
    "access_estimated",
    "transfer_cost",
    "currency",
    "start",
    "end",
    "nights",
    "days_away",
    "hours_at_destination",
    "price_per_24h",
    "leave_days",
    "leave_dates",
    "out_from",
    "out_to",
    "out_departure",
    "out_arrival",
    "out_flights",
    "out_airline",
    "out_stops",
    "out_price",
    "ret_from",
    "ret_to",
    "ret_departure",
    "ret_arrival",
    "ret_flights",
    "ret_airline",
    "ret_stops",
    "ret_price",
    "destination_transfer_km",
    "destination_transfer_minutes",
    "home_transfer_km",
    "out_url",
    "ret_url",
]


def to_csv(result: SearchResult) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for rank, t in enumerate(result.trips, 1):
        o, r = t.outbound, t.inbound
        writer.writerow(
            {
                "rank": rank,
                "price": t.price,
                "flight_price": t.flight_price,
                "access_cost": t.access_cost,
                "access_estimated": t.access_estimated,
                "transfer_cost": t.transfer_cost,
                "currency": t.currency,
                "start": t.start.isoformat(),
                "end": t.end.isoformat(),
                "nights": t.nights,
                "days_away": t.days_away,
                "hours_at_destination": round(t.hours_at_destination, 1),
                "price_per_24h": round(t.price_per_24h, 2),
                "leave_days": t.leave.total,
                "leave_dates": " ".join(d.day.isoformat() for d in t.leave.leave_days),
                "out_from": o.origin,
                "out_to": o.destination,
                "out_departure": o.departure.isoformat(timespec="minutes"),
                "out_arrival": o.arrival.isoformat(timespec="minutes"),
                "out_flights": o.flight_codes,
                "out_airline": o.airline,
                "out_stops": o.stops,
                "out_price": o.price,
                "ret_from": r.origin,
                "ret_to": r.destination,
                "ret_departure": r.departure.isoformat(timespec="minutes"),
                "ret_arrival": r.arrival.isoformat(timespec="minutes"),
                "ret_flights": r.flight_codes,
                "ret_airline": r.airline,
                "ret_stops": r.stops,
                "ret_price": r.price,
                "destination_transfer_km": (
                    t.destination_transfer.road_km_estimate if t.destination_transfer else ""
                ),
                "destination_transfer_minutes": (
                    t.destination_transfer.minutes if t.destination_transfer else ""
                ),
                "home_transfer_km": t.home_transfer.road_km_estimate if t.home_transfer else "",
                "out_url": o.booking_url or "",
                "ret_url": r.booking_url or "",
            }
        )
    return buf.getvalue()
