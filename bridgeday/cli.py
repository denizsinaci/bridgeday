"""Command-line interface (Typer + Rich)."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import typer
import typer.core
from rich.console import Console
from rich.logging import RichHandler
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from bridgeday import __version__

#: What a bare ``--html`` (no path) turns into before Click parses it.
HTML_AUTO = ""


class _Command(typer.core.TyperCommand):
    """Lets ``--html`` take an optional value: ``--html`` or ``--html PATH``."""

    def parse_args(self, ctx, args):  # type: ignore[no-untyped-def]
        fixed: list[str] = []
        for i, arg in enumerate(args):
            following = args[i + 1] if i + 1 < len(args) else None
            if arg == "--html" and (following is None or following.startswith("-")):
                fixed.append(f"--html={HTML_AUTO}")
            else:
                fixed.append(arg)
        return super().parse_args(ctx, fixed)


app = typer.Typer(
    add_completion=False,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
    no_args_is_help=True,
)
err = Console(stderr=True)

WHERE = "Where"
WHEN = "When"
LEAVE = "Leave rules"
FLIGHTS = "Flights"
OUTPUT = "Output"
MISC = "Other"


class RichProgress:
    """Adapter from the engine's progress protocol to a Rich progress bar."""

    def __init__(self, console: Console, enabled: bool = True):
        self.enabled = enabled
        self._progress: Progress | None = None
        self._task: TaskID | None = None
        self.console = console

    def phase(self, name: str, total: int) -> None:
        if not self.enabled:
            return
        self._progress = Progress(
            TextColumn("[bold blue]{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=self.console,
            transient=True,
        )
        self._progress.start()
        self._task = self._progress.add_task(name, total=total)

    def advance(self, n: int = 1) -> None:
        if self._progress is not None and self._task is not None:
            self._progress.advance(self._task, n)

    def done(self) -> None:
        if self._progress is not None:
            self._progress.stop()
            self._progress = None


def _version(value: bool) -> None:
    if value:
        typer.echo(f"bridgeday {__version__}")
        raise typer.Exit()


def _make_provider(config, use_cache: bool):  # type: ignore[no-untyped-def]
    """Build the (cached) flight provider. Separate so tests can swap it."""
    from bridgeday.cache import Cache
    from bridgeday.providers.base import CachingProvider
    from bridgeday.providers.fli_provider import FliProvider

    inner = FliProvider(currency=config.currency, adults=config.adults, max_stops=config.max_stops)
    cache = Cache(ttl_seconds=config.cache_ttl_hours * 3600) if use_cache else None
    return CachingProvider(inner, cache)


@app.command(
    help=(
        "Find the cheapest short getaway that makes the most of weekends and public holidays.\n\n"
        "Example:\n\n"
        "  bridgeday --from NUE --home-radius 200 --to ES --start 2027-01-01 --end 2027-03-31 "
        "--leave 2 --country-holidays DE --state BY\n\n"
        "Prefer a form in your browser? Run [b]bridgeday ui[/]."
    ),
    epilog=(
        "Uses Google Flights through the unofficial fli library. Not affiliated with Google. "
        "Please keep request volumes low."
    ),
    cls=_Command,
)
def search(
    origins: str | None = typer.Option(
        None,
        "--from",
        "-f",
        help="Home airport(s), e.g. [b]NUE[/] or [b]NUE,MUC[/].",
        rich_help_panel=WHERE,
    ),
    home_radius: float | None = typer.Option(
        None,
        "--home-radius",
        metavar="KM",
        help="Also fly from commercial airports within this distance of each home airport. "
        "[dim]\\[default: 0][/]",
        rich_help_panel=WHERE,
    ),
    destinations: str | None = typer.Option(
        None,
        "--to",
        "-t",
        help="Country code ([b]ES[/]) and/or airports ([b]AGP,ALC,VLC[/]).",
        rich_help_panel=WHERE,
    ),
    home_access: str | None = typer.Option(
        None,
        "--home-access",
        metavar="AIRPORT=COST:MIN,...",
        help="Cost (each way, in --currency) and minutes from your door to a home airport, "
        "e.g. [b]NUE=5:30,FMM=35:180[/]. Added to the price and to the workday timing. "
        "[dim]\\[default: estimated from the distance to the first --from airport: road km = "
        "straight line × 1.3, 80 km/h + 20 min, 0.15 per road km][/]",
        rich_help_panel=WHERE,
    ),
    home_ground_km: float | None = typer.Option(
        None,
        "--home-ground-km",
        metavar="KM",
        help="Allow returning to a different home airport up to this many km by road from the "
        "departure airport (estimated: straight line × 1.3, the figure the table shows). "
        "[b]0[/] = come back to the airport you left from. [dim]\\[default: 0][/]",
        rich_help_panel=WHERE,
    ),
    dest_ground_km: float | None = typer.Option(
        None,
        "--dest-ground-km",
        metavar="KM",
        help="Allow flying home from a different destination airport up to this many km by road "
        "from the arrival airport (estimated: straight line × 1.3, the figure the table shows). "
        "The transfer's estimated cost is added to the price and its time taken off the hours "
        "there. [dim]\\[default: 300][/]",
        rich_help_panel=WHERE,
    ),
    max_ground_km: float | None = typer.Option(None, "--max-ground-km", hidden=True),
    start: str | None = typer.Option(
        None,
        "--start",
        metavar="YYYY-MM-DD",
        help="First possible departure date.",
        rich_help_panel=WHEN,
    ),
    end: str | None = typer.Option(
        None,
        "--end",
        metavar="YYYY-MM-DD",
        help="Last possible departure date (the return may be later).",
        rich_help_panel=WHEN,
    ),
    months: str | None = typer.Option(
        None,
        "--months",
        metavar="YYYY-MM..YYYY-MM",
        help="Shortcut for --start/--end, e.g. [b]2027-01..2027-03[/].",
        rich_help_panel=WHEN,
    ),
    min_nights: int | None = typer.Option(
        None,
        "--min-nights",
        help="Minimum nights away. [dim]\\[default: 2][/]",
        rich_help_panel=WHEN,
    ),
    max_nights: int | None = typer.Option(
        None,
        "--max-nights",
        help="Maximum nights away. [dim]\\[default: leave + 4][/]",
        rich_help_panel=WHEN,
    ),
    min_hours: float | None = typer.Option(
        None,
        "--min-hours",
        metavar="HOURS",
        help="Minimum hours at the destination, from landing to the return departure. "
        "[dim]\\[default: 0][/]",
        rich_help_panel=WHEN,
    ),
    leave: int | None = typer.Option(
        None,
        "--leave",
        "-l",
        help="Maximum leave days you are willing to take. [b]Required.[/]",
        rich_help_panel=LEAVE,
    ),
    country_holidays: str | None = typer.Option(
        None,
        "--country-holidays",
        metavar="CC",
        help="Country for public holidays. [dim]\\[default: country of the first home airport][/]",
        rich_help_panel=LEAVE,
    ),
    state: str | None = typer.Option(
        None,
        "--state",
        help="Subdivision for regional holidays, e.g. [b]BY[/] (Bavaria).",
        rich_help_panel=LEAVE,
    ),
    work_end: str | None = typer.Option(
        None,
        "--work-end",
        metavar="HH:MM",
        help="When your workday ends. A workday departure is free of leave if it leaves at or "
        "after work end + time to the airport + check-in buffer. [dim]\\[default: 17:00][/]",
        rich_help_panel=LEAVE,
    ),
    checkin_buffer: int | None = typer.Option(
        None,
        "--checkin-buffer",
        metavar="MIN",
        help="Minutes needed at the airport before departure. [dim]\\[default: 90][/]",
        rich_help_panel=LEAVE,
    ),
    arrive_before: str | None = typer.Option(
        None,
        "--arrive-before",
        metavar="HH:MM",
        help="On a workday, being home (landing + time from the airport) by this time costs no "
        "leave. [dim]\\[default: 08:30][/]",
        rich_help_panel=LEAVE,
    ),
    earliest_start: str | None = typer.Option(
        None,
        "--earliest-start",
        metavar="HH:MM",
        help="Earliest you leave home on any day; flights departing before this + time to the "
        "airport are skipped. [dim]\\[default: 06:00][/]",
        rich_help_panel=LEAVE,
    ),
    depart_after: str | None = typer.Option(None, "--depart-after", hidden=True),
    workdays: str | None = typer.Option(
        None,
        "--workdays",
        help="Your working days, e.g. [b]mon-fri[/] or [b]mon,tue,thu[/].",
        rich_help_panel=LEAVE,
    ),
    extra_days_off: str | None = typer.Option(
        None,
        "--extra-days-off",
        metavar="DATES",
        help="Dates you already have off, e.g. [b]2027-02-15,2027-03-01..2027-03-03[/].",
        rich_help_panel=LEAVE,
    ),
    max_stops: int | None = typer.Option(
        None,
        "--max-stops",
        help="Maximum stops per direction (0-2). [dim]\\[default: 1][/]",
        rich_help_panel=FLIGHTS,
    ),
    currency: str | None = typer.Option(
        None, "--currency", help="Price currency. [dim]\\[default: EUR][/]", rich_help_panel=FLIGHTS
    ),
    adults: int | None = typer.Option(
        None,
        "--adults",
        help="Number of adult travellers. [dim]\\[default: 1][/]",
        rich_help_panel=FLIGHTS,
    ),
    top: int | None = typer.Option(
        None,
        "--top",
        "-n",
        help="Number of results. [dim]\\[default: 10][/]",
        rich_help_panel=OUTPUT,
    ),
    output_format: str | None = typer.Option(
        None,
        "--format",
        help="[b]table[/], [b]json[/] or [b]csv[/]. [dim]\\[default: table][/]",
        rich_help_panel=OUTPUT,
    ),
    html: str | None = typer.Option(
        None,
        "--html",
        metavar="[PATH]",
        help="Also write a self-contained HTML report. Alone: save it to the cache folder and "
        "open it in your browser; with PATH: write it there without opening.",
        rich_help_panel=OUTPUT,
        show_default=False,
    ),
    lang: str | None = typer.Option(
        None,
        "--lang",
        metavar="en|tr|de",
        help="Language the HTML report opens in (it can switch to the others). The terminal "
        "output stays in English. [dim]\\[default: en][/]",
        rich_help_panel=OUTPUT,
        show_default=False,
    ),
    wide: bool = typer.Option(
        False,
        "--wide",
        "-w",
        help="Full table with flight numbers, access, ground transfers and alternatives "
        "(needs ~200 columns). The default table fits ~120.",
        rich_help_panel=OUTPUT,
    ),
    sort: str | None = typer.Option(
        None,
        "--sort",
        help="Order results by [b]price[/], [b]value[/] (price per 24 h at the destination) or "
        "[b]leave[/] (fewest leave days). [dim]\\[default: price][/]",
        rich_help_panel=OUTPUT,
    ),
    config_file: Path | None = typer.Option(
        None,
        "--config",
        "-c",
        exists=False,
        dir_okay=False,
        help="TOML file with any of these options (flags override it).",
        rich_help_panel=MISC,
    ),
    candidates: int | None = typer.Option(
        None,
        "--candidates",
        help="Trips verified with real flights per round. [dim]\\[default: 40][/]",
        rich_help_panel=MISC,
    ),
    workers: int | None = typer.Option(
        None,
        "--workers",
        help="Concurrent requests (1-8). [dim]\\[default: 4][/]",
        rich_help_panel=MISC,
    ),
    refine_airports: int | None = typer.Option(
        None,
        "--refine-airports",
        metavar="N",
        help="Re-search the best dates of the N most promising destination airports one by one, "
        "to catch connections the country search misses ([b]0[/] = off). [dim]\\[default: 5][/]",
        rich_help_panel=MISC,
    ),
    sweep: str | None = typer.Option(
        None,
        "--sweep",
        help="How countries are searched: [b]auto[/], [b]country[/] (one request per date) or "
        "[b]airports[/] (per group of 10 airports; slower, more complete). "
        "[dim]\\[default: auto][/]",
        rich_help_panel=MISC,
    ),
    cache_ttl: float | None = typer.Option(
        None,
        "--cache-ttl",
        metavar="HOURS",
        help="Reuse cached prices this long. [dim]\\[default: 6][/]",
        rich_help_panel=MISC,
    ),
    no_cache: bool = typer.Option(
        False, "--no-cache", help="Ignore and do not write the cache.", rich_help_panel=MISC
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help="Show airports, dates and request count, then stop.",
        rich_help_panel=MISC,
    ),
    clear_cache: bool = typer.Option(
        False, "--clear-cache", help="Delete cached prices and exit.", rich_help_panel=MISC
    ),
    update_airports: bool = typer.Option(
        False,
        "--update-airports",
        help="Download the latest OurAirports data and exit.",
        rich_help_panel=MISC,
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Log details to stderr.", rich_help_panel=MISC
    ),
    version: bool = typer.Option(
        False,
        "--version",
        callback=_version,
        is_eager=True,
        help="Show the version and exit.",
        rich_help_panel=MISC,
    ),
) -> None:
    _setup_logging(verbose)
    if clear_cache or update_airports:
        _maintenance(clear_cache, update_airports)
        raise typer.Exit()

    from bridgeday.airports import AirportDB
    from bridgeday.config import ConfigError, build_config
    from bridgeday.output import render_header, render_table, to_csv, to_json
    from bridgeday.search import SearchEngine, build_plan, make_rules

    replaced = {
        "--depart-after": (depart_after, "use --work-end (plus --checkin-buffer, --home-access)"),
        "--max-ground-km": (max_ground_km, "use --home-ground-km and --dest-ground-km"),
    }
    for flag, (value, hint) in replaced.items():
        if value is not None:
            err.print(f"[bold red]Error:[/] {flag} was removed; {hint}.")
            raise typer.Exit(2)

    cli_values = {
        "origins": origins,
        "home_radius_km": home_radius,
        "destinations": destinations,
        "home_access": home_access,
        "home_ground_km": home_ground_km,
        "dest_ground_km": dest_ground_km,
        "start": start,
        "end": end,
        "months": months,
        "min_nights": min_nights,
        "max_nights": max_nights,
        "min_hours": min_hours,
        "leave": leave,
        "holiday_country": country_holidays,
        "holiday_state": state,
        "work_end": work_end,
        "checkin_buffer_min": checkin_buffer,
        "arrive_before": arrive_before,
        "earliest_start": earliest_start,
        "workdays": workdays,
        "extra_days_off": extra_days_off,
        "max_stops": max_stops,
        "currency": currency,
        "adults": adults,
        "top": top,
        "output_format": output_format,
        "wide": True if wide else None,
        "html": html,
        "lang": lang,
        "sort": sort,
        "candidates": candidates,
        "workers": workers,
        "sweep": sweep,
        "refine_airports": refine_airports,
        "cache_ttl_hours": cache_ttl,
        "no_cache": True if no_cache else None,
    }
    try:
        config = build_config(cli_values, config_file)
        db = AirportDB.load()
        rules, region = make_rules(config, db)
        provider = _make_provider(config, use_cache=config.use_cache)
        plan = build_plan(config, db, provider, rules, holiday_region=region)
    except (ConfigError, KeyError, ValueError) as exc:
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        err.print(f"[bold red]Error:[/] {message}")
        raise typer.Exit(2) from None

    if dry_run:
        _print_plan(config, plan, db, provider)
        raise typer.Exit()

    machine = config.output_format != "table"
    progress = RichProgress(err, enabled=err.is_terminal or verbose)
    engine = SearchEngine(config, provider, db, rules, plan, progress=progress)
    out = Console()
    if not machine:
        render_header(out, config, plan, db, rules)
        err.print(
            f"[dim]Searching {len(plan.homes)} home × {len(plan.destinations)} destination "
            f"airports over {len(plan.outbound_dates)} departure dates "
            f"(≈{plan.phase1_requests} calendar queries)…[/]"
        )
    try:
        result = engine.run()
    except KeyboardInterrupt:
        err.print("[yellow]Interrupted. Finished requests are cached for the next run.[/]")
        raise typer.Exit(130) from None

    if config.output_format == "json":
        sys.stdout.write(to_json(result, config, rules) + "\n")
    elif config.output_format == "csv":
        sys.stdout.write(to_csv(result))
    else:
        render_table(out, result, config, db, rules, with_header=False)
    if config.html is not None:
        from bridgeday.names import Names
        from bridgeday.output import to_payload
        from bridgeday.report import write_report

        path = write_report(
            to_payload(result, config, rules),
            Path(config.html).expanduser() if config.html else None,
            open_browser=not config.html,
            lang=config.lang,
            names=Names(db),
        )
        err.print(f"[dim]HTML report: {path}[/]")
    if not result.trips:
        raise typer.Exit(1)


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.INFO if verbose else logging.WARNING,
        format="%(message)s",
        handlers=[RichHandler(console=err, show_path=False, show_time=False)],
        force=True,
    )
    # fli logs every failed page and unknown airport; bridgeday summarises failures itself.
    logging.getLogger("fli").setLevel(logging.INFO if verbose else logging.CRITICAL)


def _maintenance(clear_cache: bool, update_airports: bool) -> None:
    if clear_cache:
        from bridgeday.cache import Cache, default_cache_path

        if default_cache_path().exists():
            removed = Cache().clear()
            err.print(f"Removed {removed} cached entries from {default_cache_path()}")
        else:
            err.print("Cache is empty.")
    if update_airports:
        from bridgeday.airports import cached_airports_path, download_airports

        path = cached_airports_path()
        count = download_airports(path)
        err.print(f"Saved {count} airports to {path}")


def _print_plan(config, plan, db, provider) -> None:  # type: ignore[no-untyped-def]
    out = Console()
    table = Table(title="Search plan", show_header=False, title_justify="left")
    table.add_column(style="bold")
    table.add_column()
    table.add_row("Home airports", ", ".join(plan.homes))
    groups: dict[str, list[str]] = {}
    for code in plan.destinations:
        groups.setdefault(db.ground_group(code), []).append(code)
    table.add_row(
        "Destinations",
        "\n".join(f"{g}: {', '.join(codes)}" for g, codes in sorted(groups.items())),
    )
    table.add_row(
        "Calendar queries",
        "\n".join(
            f"{', '.join(h.airports)} ⇄ {d.label}"
            for h in plan.home_endpoints
            for d in plan.dest_endpoints
        ),
    )
    table.add_row(
        "Outbound dates",
        f"{len(plan.outbound_dates)} ({plan.outbound_dates[0]} … {plan.outbound_dates[-1]})"
        if plan.outbound_dates
        else "none",
    )
    table.add_row("Return dates", f"{len(plan.return_dates)}")
    table.add_row("Holidays", plan.holiday_region or "none")
    table.add_row(
        "Home access",
        "\n".join(
            f"{code}: {'~' if a.estimated else ''}{a.cost:g} {config.currency}, "
            f"{'~' if a.estimated else ''}{a.minutes} min each way"
            for code, a in plan.access.items()
        ),
    )
    table.add_row("Phase 1 requests", f"≈{plan.phase1_requests} (before cache)")
    if config.refine_airports:
        table.add_row(
            "Refinement requests",
            f"≤{plan.max_refine_requests(config.refine_airports)} "
            f"(best dates of the {config.refine_airports} cheapest destination airports)",
        )
    table.add_row("Phase 3 requests", f"≤{2 * config.candidates} per round (one per distinct leg)")
    out.print(table)
    for note in plan.notes:
        out.print(f"[yellow]{note}[/]")


ui_app = typer.Typer(
    add_completion=False,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
)


@ui_app.command(
    help=(
        "Open bridgeday in your browser: a search form with live progress and the HTML report, "
        "in English, Turkish or German.\n\n"
        "Runs a small server on this computer only (127.0.0.1) that answers nobody but the "
        "browser tab it opens. Press Ctrl-C here, or Quit in the page, to stop it."
    )
)
def ui(
    port: int = typer.Option(
        0,
        "--port",
        help="Port to listen on. [dim]\\[default: any free port][/]",
        show_default=False,
    ),
    no_browser: bool = typer.Option(
        False, "--no-browser", help="Don't open the browser; just print the address."
    ),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Log details to stderr."),
) -> None:
    _setup_logging(verbose)
    from bridgeday.ui import serve

    try:
        serve(
            port=port,
            open_browser=not no_browser,
            echo=lambda text: err.print(text, markup=False, highlight=False),
        )
    except OSError as exc:
        err.print(f"[bold red]Error:[/] could not start the web UI: {exc}")
        raise typer.Exit(1) from None


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "ui":
        ui_app(args=sys.argv[2:], prog_name="bridgeday ui")
        return
    app()


if __name__ == "__main__":
    main()
