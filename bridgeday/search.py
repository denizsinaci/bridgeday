"""The three-phase search engine.

1. **Calendar sweep.** For every departure date that could start (or end) a
   valid trip, ask the provider for one-way prices from the home airports to
   the destination area and back. With an area-capable provider this is one
   request per date and direction, however many airports are involved.
2. **Combine.** In memory, pair outbound and return day prices into trips
   whose airports are ground-connected, whose length is within bounds and
   whose optimistic leave cost fits the budget. Keep the cheapest ``K``,
   at most a few per (outbound date, return date) so they span weekends.
3. **Verify.** Fetch the full flight list for every leg of those candidates,
   compute the exact leave cost from real departure/arrival times and keep,
   per candidate, the cheapest flight pair for each leave cost.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Protocol, TypeVar

from bridgeday.airports import AirportDB
from bridgeday.calendar import LeaveRules, feasible_dates, load_public_holidays
from bridgeday.config import ConfigError, SearchConfig
from bridgeday.models import (
    NO_ACCESS,
    DayPrice,
    GroundTransfer,
    HomeAccess,
    Leg,
    Trip,
    ground_cost,
    ground_minutes,
    road_km_estimate,
)
from bridgeday.providers.base import Endpoint, FlightProvider, ProviderError, restrict

log = logging.getLogger(__name__)

#: Candidates kept per (outbound date, return date) in phase 2.
CANDIDATES_PER_DATES = 3
#: Trips shown per (outbound date, return date) in the final ranking.
RESULTS_PER_DATES = 2
#: Extra phase-3 rounds when too few candidates survive verification.
MAX_VERIFY_ROUNDS = 3
#: Phase-1 refinement: cheapest candidate date pairs re-searched per destination airport.
REFINE_DATE_PAIRS = 3
#: Consecutive throttling answers after which the search stops early.
THROTTLE_BREAKER = 8

T = TypeVar("T")


class Progress(Protocol):
    def phase(self, name: str, total: int) -> None: ...
    def advance(self, n: int = 1) -> None: ...
    def done(self) -> None: ...


class NullProgress:
    def phase(self, name: str, total: int) -> None:
        pass

    def advance(self, n: int = 1) -> None:
        pass

    def done(self) -> None:
        pass


class SearchAborted(RuntimeError):
    """Raised when the provider keeps refusing requests (or the search is cancelled)."""


#: Progress phase labels, and the short keys the web UI translates them by.
PHASE_SWEEP = "Phase 1/3 · calendar sweep"
PHASE_REFINE = "Phase 1/3 · refining best airports"
PHASE_VERIFY = "Phase 3/3 · verifying flights"
PHASE_KEYS = {PHASE_SWEEP: "sweep", PHASE_REFINE: "refine", PHASE_VERIFY: "verify"}


def today() -> date:
    """The current date (a seam for tests)."""
    return date.today()


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


@dataclass
class SearchPlan:
    homes: list[str]
    destinations: list[str]
    home_endpoints: list[Endpoint]
    dest_endpoints: list[Endpoint]
    outbound_dates: list[date]
    return_dates: list[date]
    holiday_region: str | None
    notes: list[str] = field(default_factory=list)
    #: The same notes as translation keys with parameters (``note.<key>``).
    note_items: list[dict[str, Any]] = field(default_factory=list)
    refined_airports: list[str] = field(default_factory=list)
    #: Access cost/time per home airport (given or estimated).
    access: dict[str, HomeAccess] = field(default_factory=dict)
    #: Airport the access estimates are measured from (the first --from airport).
    access_anchor: str | None = None

    @property
    def phase1_requests(self) -> int:
        pairs = len(self.home_endpoints) * len(self.dest_endpoints)
        return pairs * (len(self.outbound_dates) + len(self.return_dates))

    def max_refine_requests(self, airports: int) -> int:
        """Upper bound on the phase-1 refinement searches for ``airports`` airports."""
        return airports * len(self.home_endpoints) * 2 * REFINE_DATE_PAIRS


def chunked(items: Sequence[T], size: int) -> list[list[T]]:
    size = max(size, 1)
    return [list(items[i : i + size]) for i in range(0, len(items), size)]


def make_rules(config: SearchConfig, db: AirportDB) -> tuple[LeaveRules, str | None]:
    """Leave rules for the configured calendar. Returns the rules and a region label."""
    country = config.holiday_country
    if country is None:
        home = config.origins[0]
        if home not in db:
            raise ConfigError(f"Unknown home airport {home!r}")
        country = db.get(home).country  # default: the home airport's country
    # One extra year each side, to name the nearest holidays outside the window.
    years = range(config.start.year - 1, config.return_window_end.year + 2)
    holidays = load_public_holidays(country, config.holiday_state, years)
    region = f"{country}-{config.holiday_state}" if config.holiday_state else country
    rules = LeaveRules(
        workdays=config.workdays,
        holidays=holidays,
        extra_days_off=frozenset(config.extra_days_off),
        work_end=config.work_end,
        checkin_buffer_min=config.checkin_buffer_min,
        arrive_before=config.arrive_before,
        earliest_start=config.earliest_start,
    )
    return rules, region


def resolve_homes(config: SearchConfig, db: AirportDB) -> list[str]:
    homes: list[str] = []
    for code in config.origins:
        if code not in db:
            raise ConfigError(f"Unknown home airport {code!r}")
        homes.append(code)
    if config.home_radius_km > 0:
        for code in config.origins:
            for airport in db.within_radius(code, config.home_radius_km):
                homes.append(airport.iata)
    homes = list(dict.fromkeys(homes))
    stray = sorted(set(config.home_access) - set(homes))
    if stray:
        raise ConfigError(
            f"--home-access names {', '.join(stray)}, which "
            f"{'is' if len(stray) == 1 else 'are'} not among the home airports "
            f"({', '.join(homes)})"
        )
    return homes


def nationwide_holidays_note(config: SearchConfig) -> str | None:
    """A hint when --country-holidays is given without --state for a country with regions."""
    example = nationwide_example(config)
    if example is None:
        return None
    return (
        f"Only nationwide {config.holiday_country} holidays are used; add --state (e.g. --state "
        f"{example}) for regional ones."
    )


def nationwide_example(config: SearchConfig) -> str | None:
    """An example region code when only nationwide holidays are used, else ``None``."""
    country = config.holiday_country
    if not country or config.holiday_state:
        return None
    import holidays as holidays_lib

    regions = holidays_lib.list_supported_countries().get(country, [])
    return regions[0] if regions else None


def estimate_access(straight_km: float) -> HomeAccess:
    """Rough door-to-airport cost and time for an airport ``straight_km`` from home.

    Same model as destination transfers: road km ≈ straight line × 1.3
    (rounded to 5 km); time = road km at 80 km/h + 20 min, rounded to
    5 minutes; cost = 0.15 per road km, rounded to whole units.
    """
    road_km = road_km_estimate(straight_km)
    return HomeAccess(cost=ground_cost(road_km), minutes=ground_minutes(road_km), estimated=True)


def resolve_access(
    config: SearchConfig, db: AirportDB, homes: Sequence[str]
) -> dict[str, HomeAccess]:
    """Access for every home airport: ``--home-access`` values, else an estimate
    from the distance to the first ``--from`` airport (where you are assumed to live)."""
    anchor = config.origins[0]
    return {
        code: config.home_access.get(code) or estimate_access(db.distance_km(anchor, code))
        for code in homes
    }


def build_plan(
    config: SearchConfig,
    db: AirportDB,
    provider: FlightProvider,
    rules: LeaveRules,
    holiday_region: str | None = None,
    on: date | None = None,
) -> SearchPlan:
    """Resolve airports and dates and decide how phase 1 will query the provider.

    ``on`` is the current date (defaults to :func:`today`); past dates are skipped.
    """
    now = on or today()
    notes: list[str] = []
    note_items: list[dict[str, Any]] = []
    homes = resolve_homes(config, db)
    per_side = max(provider.max_airports_per_side, 1)

    destinations: list[str] = []
    dest_endpoints: list[Endpoint] = []
    loose_airports: list[str] = []
    for token in config.destinations:
        if len(token) == 2:
            airports = [a.iata for a in db.in_country(token) if a.iata not in homes]
            if not airports:
                raise ConfigError(f"No airports with scheduled service found for country {token!r}")
            destinations.extend(airports)
            area_ok = provider.supports_country(token) and per_side > 1
            if config.sweep == "country" and not area_ok:
                notes.append(f"{token}: whole-country search not available, searching per airport")
                note_items.append({"key": "no_country_search", "params": {"place": token}})
            if area_ok and config.sweep in ("auto", "country"):
                dest_endpoints.append(Endpoint(tuple(airports), country=token))
            else:
                loose_airports.extend(airports)
        else:
            if token not in db:
                raise ConfigError(f"Unknown destination airport {token!r}")
            if token not in homes:
                destinations.append(token)
                loose_airports.append(token)
    destinations = list(dict.fromkeys(destinations))
    loose_airports = list(dict.fromkeys(loose_airports))
    if not destinations:
        raise ConfigError("No destination airports left (they are all home airports)")
    dest_endpoints.extend(Endpoint(tuple(c)) for c in chunked(loose_airports, per_side))
    home_endpoints = [Endpoint(tuple(c)) for c in chunked(homes, per_side)]

    start = max(config.start, now)
    if start > config.end:
        raise ConfigError("The travel window is entirely in the past")
    if start > config.start:
        notes.append(f"Window starts in the past; searching from {start.isoformat()}")
        note_items.append({"key": "window_past", "params": {"date": start.isoformat()}})
    note = nationwide_holidays_note(config)
    if note:
        notes.append(note)
        note_items.append(
            {
                "key": "nationwide",
                "params": {
                    "country": config.holiday_country,
                    "example": nationwide_example(config),
                },
            }
        )
    outbound, inbound = feasible_dates(
        rules, start, config.end, config.leave, config.min_nights, config.max_nights
    )
    return SearchPlan(
        homes=homes,
        destinations=destinations,
        home_endpoints=home_endpoints,
        dest_endpoints=dest_endpoints,
        outbound_dates=outbound,
        return_dates=inbound,
        holiday_region=holiday_region,
        notes=notes,
        note_items=note_items,
        access=resolve_access(config, db, homes),
        access_anchor=config.origins[0],
    )


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Candidate:
    """A phase-2 trip based on calendar prices (dates and airports, no flights yet)."""

    out_origin: str
    out_dest: str
    out_day: date
    out_price: float
    ret_origin: str
    ret_dest: str
    ret_day: date
    ret_price: float
    optimistic_leave: int
    #: Home access both ways plus the estimated destination transfer.
    extra_cost: float = 0.0

    @property
    def total(self) -> float:
        return self.out_price + self.ret_price + self.extra_cost


@dataclass
class SearchStats:
    phase1_tasks: int = 0
    phase1_failed: int = 0
    refine_tasks: int = 0
    refine_failed: int = 0
    phase3_tasks: int = 0
    phase3_failed: int = 0
    provider_requests: int = 0
    cache_hits: int = 0
    candidates: int = 0
    verified: int = 0
    seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)
    #: The same warnings as translation keys with parameters (``warning.<key>``).
    warning_items: list[dict[str, Any]] = field(default_factory=list)

    def warn(self, text: str, key: str, **params: Any) -> None:
        self.warnings.append(text)
        self.warning_items.append({"key": key, "params": params})


@dataclass
class SearchResult:
    trips: list[Trip]
    best_by_leave: dict[int, Trip]
    best_value: Trip | None
    plan: SearchPlan
    stats: SearchStats
    #: Per leave count 0..--leave: how thoroughly that bucket was checked.
    leave_checks: dict[int, LeaveCheck] = field(default_factory=dict)


def _may_cost(candidate: Candidate, leave: int) -> bool:
    """Whether real flight times could make this candidate cost ``leave`` days.

    The candidate's leave is a best case (leave home after work, land before
    work starts). Real times can add a day at each end, never more.
    """
    return candidate.optimistic_leave <= leave <= candidate.optimistic_leave + 2


@dataclass(frozen=True)
class LeaveCheck:
    """How a leave-day bucket was searched.

    ``verified``: candidates that could cost this many leave days and went
    through phase 3. ``cheapest_open``: the lowest estimate among those not
    verified (None when all were), so a cheaper trip can be ruled out.
    """

    verified: int
    cheapest_open: float | None

    @property
    def exhaustive(self) -> bool:
        return self.cheapest_open is None


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

Grid = dict[tuple[str, str], dict[date, float]]


class SearchEngine:
    def __init__(
        self,
        config: SearchConfig,
        provider: FlightProvider,
        db: AirportDB,
        rules: LeaveRules,
        plan: SearchPlan,
        progress: Progress | None = None,
    ):
        self.config = config
        self.provider = provider
        self.db = db
        self.rules = rules
        self.plan = plan
        self.progress: Progress = progress or NullProgress()
        self.stats = SearchStats()
        # Which phase-1 queries covered each airport pair on each day (phase 3
        # merges their rows with the single-route search, at no extra cost).
        self._areas_of: dict[tuple[str, str, date], list[tuple[Endpoint, Endpoint]]] = defaultdict(
            list
        )
        self._transfers: dict[tuple[str, str], GroundTransfer] = {}
        self._throttle_lock = threading.Lock()
        self._consecutive_throttled = 0
        self._aborted = False
        self.cancelled = False

    def cancel(self) -> None:
        """Stop the search soon: queued requests are skipped, running ones finish.

        :meth:`run` then returns what was found so far; check :attr:`cancelled`.
        """
        self.cancelled = True
        self._aborted = True

    # -- helpers ---------------------------------------------------------------

    def _access(self, airport: str) -> HomeAccess:
        return self.plan.access.get(airport, NO_ACCESS)

    def _transfer(self, arrival_airport: str, return_airport: str) -> GroundTransfer | None:
        """Estimated ground transfer at the destination, or ``None`` if same airport."""
        if arrival_airport == return_airport:
            return None
        key = (arrival_airport, return_airport)
        if key not in self._transfers:
            distance = self.db.distance_km(arrival_airport, return_airport)
            self._transfers[key] = GroundTransfer(arrival_airport, return_airport, distance)
        return self._transfers[key]

    def _run_parallel(
        self, tasks: Sequence[T], fn: Callable[[T], object], phase: str
    ) -> list[tuple[T, object | Exception]]:
        """Run ``fn`` over ``tasks`` with the configured worker count.

        Returns ``(task, result_or_exception)``. Stops early (remaining tasks
        fail with :class:`SearchAborted`) if the provider keeps throttling.
        """
        self.progress.phase(phase, len(tasks))
        results: list[tuple[T, object | Exception]] = []

        def guarded(task: T) -> object:
            if self._aborted:
                raise SearchAborted(
                    "cancelled" if self.cancelled else "stopped after repeated refusals"
                )
            try:
                value = fn(task)
            except ProviderError as exc:
                with self._throttle_lock:
                    if exc.throttled:
                        self._consecutive_throttled += 1
                        if self._consecutive_throttled >= THROTTLE_BREAKER:
                            self._aborted = True
                raise
            with self._throttle_lock:
                self._consecutive_throttled = 0
            return value

        pool = ThreadPoolExecutor(max_workers=self.config.workers)
        try:
            futures = {pool.submit(guarded, t): t for t in tasks}
            for future in as_completed(futures):
                task = futures[future]
                try:
                    results.append((task, future.result()))
                except Exception as exc:
                    if not isinstance(exc, (ProviderError, SearchAborted)):
                        log.exception("unexpected error in %s", phase)
                    results.append((task, exc))
                self.progress.advance()
        except BaseException:
            # Ctrl-C or similar: drop queued work instead of finishing it.
            self._aborted = True
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        pool.shutdown(wait=True)
        self.progress.done()
        return results

    # -- phase 1 -----------------------------------------------------------------

    def sweep(self) -> tuple[Grid, Grid]:
        tasks: list[tuple[str, Endpoint, Endpoint, date]] = []
        for home in self.plan.home_endpoints:
            for dest in self.plan.dest_endpoints:
                tasks += [("out", home, dest, d) for d in self.plan.outbound_dates]
                tasks += [("ret", dest, home, d) for d in self.plan.return_dates]
        self.stats.phase1_tasks = len(tasks)

        def run(task: tuple[str, Endpoint, Endpoint, date]) -> object:
            _, origin, dest, day = task
            return self.provider.day_prices(origin, dest, day, day)

        out_grid: Grid = defaultdict(dict)
        ret_grid: Grid = defaultdict(dict)
        found_per_endpoint: dict[str, int] = defaultdict(int)
        failed_per_endpoint: dict[str, int] = defaultdict(int)
        for (direction, origin, dest, _day), result in self._run_parallel(tasks, run, PHASE_SWEEP):
            area = dest if direction == "out" else origin
            if isinstance(result, Exception):
                self.stats.phase1_failed += 1
                failed_per_endpoint[area.key] += 1
                continue
            grid = out_grid if direction == "out" else ret_grid
            for price in result:  # type: ignore[attr-defined]
                if price.origin not in origin or price.destination not in dest:
                    continue
                found_per_endpoint[area.key] += 1
                self._record(grid, price, origin, dest)

        if self._aborted and not self.cancelled:
            self.stats.warn(
                "Google refused repeated requests, so the sweep stopped early and results are "
                "partial. Wait a few minutes and run again (finished requests are cached).",
                "throttled",
            )
        elif self.stats.phase1_failed and not self.cancelled:
            self.stats.warn(
                f"{self.stats.phase1_failed} of {len(tasks)} calendar requests failed; "
                "some dates may be missing.",
                "calendar_failed",
                failed=self.stats.phase1_failed,
                total=len(tasks),
            )

        # A whole-country search that found nothing at all is suspicious (e.g. an
        # outdated place ID): redo that country airport by airport.
        retry = [
            ep
            for ep in self.plan.dest_endpoints
            if ep.country and not found_per_endpoint[ep.key] and not failed_per_endpoint[ep.key]
        ]
        if retry and not self._aborted:
            per_side = max(self.provider.max_airports_per_side, 1)
            for ep in retry:
                self.stats.warn(
                    f"Whole-country search for {ep.country} returned nothing; retried per airport.",
                    "country_retry",
                    country=ep.country,
                )
                self.plan.dest_endpoints.remove(ep)
                self.plan.dest_endpoints.extend(
                    Endpoint(tuple(c)) for c in chunked(list(ep.airports), per_side)
                )
            extra_out, extra_ret = self.sweep()
            for grid, extra in ((out_grid, extra_out), (ret_grid, extra_ret)):
                for pair, days in extra.items():
                    grid[pair].update(days)
        return out_grid, ret_grid

    def _record(self, grid: Grid, price: DayPrice, origin: Endpoint, dest: Endpoint) -> None:
        days = grid[(price.origin, price.destination)]
        if price.day not in days or price.price < days[price.day]:
            days[price.day] = price.price
        areas = self._areas_of[(price.origin, price.destination, price.day)]
        if (origin, dest) not in areas:
            areas.append((origin, dest))

    def refine(self, out_grid: Grid, ret_grid: Grid, combos: Sequence[Candidate]) -> int:
        """Re-search the best dates of the most promising destination airports.

        Area searches return a sample of itineraries, so connections are often
        missing or overpriced. For the ``refine_airports`` destination airports
        with the cheapest phase-2 trips, this runs an extra search from the
        home airports to that one airport on the dates of its cheapest
        candidates, and merges the rows into the grids. Returns the number of
        tasks run.
        """
        cfg = self.config
        if cfg.refine_airports <= 0 or self._aborted:
            return 0
        best: dict[str, list[Candidate]] = defaultdict(list)
        for c in combos:  # cheapest first
            for airport in {c.out_dest, c.ret_origin}:
                if len(best[airport]) < REFINE_DATE_PAIRS:
                    best[airport].append(c)
        single = {ep.airports[0] for ep in self.plan.dest_endpoints if len(ep.airports) == 1}
        airports = [a for a in best if a not in single][: cfg.refine_airports]
        tasks: list[tuple[str, Endpoint, Endpoint, date]] = []
        for airport in airports:
            target = Endpoint.of(airport)
            out_days = sorted({c.out_day for c in best[airport] if c.out_dest == airport})
            ret_days = sorted({c.ret_day for c in best[airport] if c.ret_origin == airport})
            for home in self.plan.home_endpoints:
                tasks += [("out", home, target, d) for d in out_days]
                tasks += [("ret", target, home, d) for d in ret_days]
        self.stats.refine_tasks = len(tasks)
        self.plan.refined_airports = airports

        def run(task: tuple[str, Endpoint, Endpoint, date]) -> object:
            _, origin, dest, day = task
            return self.provider.day_prices(origin, dest, day, day)

        for (direction, origin, dest, _day), result in self._run_parallel(tasks, run, PHASE_REFINE):
            if isinstance(result, Exception):
                self.stats.refine_failed += 1
                continue
            grid = out_grid if direction == "out" else ret_grid
            for price in result:  # type: ignore[attr-defined]
                if price.origin in origin and price.destination in dest:
                    self._record(grid, price, origin, dest)
        return len(tasks)

    # -- phase 2 -----------------------------------------------------------------

    def combine(self, out_grid: Grid, ret_grid: Grid) -> list[Candidate]:
        cfg = self.config
        dest_airports = sorted({d for (_, d) in out_grid} | {o for (o, _) in ret_grid})
        dest_links = self.db.connected_sets(dest_airports, cfg.dest_ground_km)
        home_links = self.db.connected_sets(self.plan.homes, cfg.home_ground_km)

        returns_by_day: dict[date, list[tuple[str, str, float]]] = defaultdict(list)
        for (origin, home), days in ret_grid.items():
            for day, price in days.items():
                returns_by_day[day].append((origin, home, price))

        leave_cache: dict[tuple[date, date], int | None] = {}

        def optimistic(d1: date, d2: date) -> int | None:
            key = (d1, d2)
            if key not in leave_cache:
                ok = self.rules.trip_dates_possible(d1, d2, cfg.leave)
                leave_cache[key] = self.rules.optimistic_leave(d1, d2) if ok else None
            return leave_cache[key]

        combos: list[Candidate] = []
        for (home, airport), days in out_grid.items():
            reachable = dest_links.get(airport, frozenset({airport}))
            homes_ok = home_links.get(home, frozenset({home}))
            out_access = self._access(home).cost
            for d1, p1 in days.items():
                if not cfg.start <= d1 <= cfg.end:
                    continue
                for nights in range(cfg.min_nights, cfg.max_nights + 1):
                    d2 = d1 + timedelta(days=nights)
                    leave = optimistic(d1, d2)
                    if leave is None:
                        continue
                    for origin, back_home, p2 in returns_by_day.get(d2, ()):
                        if origin in reachable and back_home in homes_ok:
                            transfer = self._transfer(airport, origin)
                            extra = out_access + self._access(back_home).cost
                            if transfer is not None:
                                extra += transfer.cost
                            combos.append(
                                Candidate(
                                    home, airport, d1, p1, origin, back_home, d2, p2, leave, extra
                                )
                            )
        combos.sort(key=lambda c: (c.total, c.optimistic_leave, c.out_day))
        return combos

    @staticmethod
    def select(
        combos: Iterable[Candidate], k: int, per_dates: int, skip: set[Candidate] | None = None
    ) -> list[Candidate]:
        """Cheapest ``k`` candidates, at most ``per_dates`` per (outbound, return) date pair."""
        chosen: list[Candidate] = []
        per: dict[tuple[date, date], int] = defaultdict(int)
        for c in combos:
            if skip and c in skip:
                continue
            key = (c.out_day, c.ret_day)
            if per[key] >= per_dates:
                continue
            per[key] += 1
            chosen.append(c)
            if len(chosen) >= k:
                break
        return chosen

    # -- phase 3 -----------------------------------------------------------------

    def _leg_options(self, origin: str, dest: str, day: date) -> list[Leg]:
        """Full flight list for one leg, merged with what phase 1 already saw."""
        options: dict[tuple[str, str, str], Leg] = {}
        error: Exception | None = None
        try:
            for leg in self.provider.flights(Endpoint.of(origin), Endpoint.of(dest), day):
                options[leg.key] = leg
        except ProviderError as exc:
            error = exc
        for area_origin, area_dest in self._areas_of.get((origin, dest, day), ()):
            if area_origin.key == origin and area_dest.key == dest:
                continue  # that was the single-route search above
            try:
                sweep_rows = self.provider.flights(area_origin, area_dest, day)
            except ProviderError:
                continue
            for leg in restrict(sweep_rows, Endpoint.of(origin), Endpoint.of(dest)):
                if leg.key not in options or leg.price < options[leg.key].price:
                    options[leg.key] = leg
        if error is not None and not options:
            raise error
        return [
            leg
            for leg in options.values()
            if leg.departure.date() == day and leg.stops <= self.config.max_stops
        ]

    def verify(self, candidates: Sequence[Candidate]) -> list[Trip]:
        legs_needed = sorted(
            {(c.out_origin, c.out_dest, c.out_day) for c in candidates}
            | {(c.ret_origin, c.ret_dest, c.ret_day) for c in candidates}
        )
        self.stats.phase3_tasks += len(legs_needed)
        options: dict[tuple[str, str, date], list[Leg]] = {}
        for task, result in self._run_parallel(
            legs_needed, lambda t: self._leg_options(*t), PHASE_VERIFY
        ):
            if isinstance(result, Exception):
                self.stats.phase3_failed += 1
                continue
            options[task] = result  # type: ignore[assignment]

        trips: list[Trip] = []
        for c in candidates:
            outs = options.get((c.out_origin, c.out_dest, c.out_day))
            rets = options.get((c.ret_origin, c.ret_dest, c.ret_day))
            if outs and rets:
                trip = self.best_trip(outs, rets)
                if trip is not None:
                    trips.append(trip)
        return trips

    def best_trip(self, outs: Sequence[Leg], rets: Sequence[Leg]) -> Trip | None:
        """Cheapest valid flight pair, with cheaper-in-leave alternatives attached.

        Evaluates every outbound × return combination; keeps the cheapest pair
        per leave cost, then drops variants that are both pricier and not
        lighter on leave than a cheaper one (a Pareto front).
        """
        cfg = self.config
        min_ground = max(timedelta(hours=cfg.min_hours), timedelta(minutes=1))
        best: dict[int, tuple[float, Leg, Leg]] = {}
        for out in outs:
            out_access = self._access(out.origin)
            if not self.rules.reachable(out.departure, out_access.minutes):
                continue  # leaves before you can get to the airport
            for ret in rets:
                nights = (ret.departure.date() - out.departure.date()).days
                if not cfg.min_nights <= nights <= cfg.max_nights:
                    continue
                transfer = self._transfer(out.destination, ret.origin)
                ground_time = timedelta(minutes=transfer.minutes if transfer else 0)
                if ret.departure - out.arrival - ground_time < min_ground:
                    continue  # also rejects a return you can't reach in time
                if ret.arrival.date() <= out.departure.date():
                    continue
                ret_access = self._access(ret.destination)
                leave = self.rules.leave_cost(
                    out.departure, ret.arrival, out_access.minutes, ret_access.minutes
                )
                if leave.total > cfg.leave or not leave.covers_free_day:
                    continue
                price = out.price + ret.price + out_access.cost + ret_access.cost
                if transfer is not None:
                    price += transfer.cost
                current = best.get(leave.total)
                if current is None or price < current[0]:
                    best[leave.total] = (price, out, ret)
        if not best:
            return None
        front: list[Trip] = []
        for _price, out, ret in sorted(best.values(), key=lambda v: (v[0], v[1].departure)):
            trip = self._make_trip(out, ret)
            if not front or trip.leave.total < min(t.leave.total for t in front):
                front.append(trip)
        primary, *alternatives = front
        return replace(primary, alternatives=tuple(alternatives))

    def _make_trip(self, out: Leg, ret: Leg) -> Trip:
        def transfer(a: str, b: str) -> GroundTransfer | None:
            return None if a == b else GroundTransfer(a, b, self.db.distance_km(a, b))

        out_access = self._access(out.origin)
        ret_access = self._access(ret.destination)
        return Trip(
            outbound=out,
            inbound=ret,
            leave=self.rules.leave_cost(
                out.departure, ret.arrival, out_access.minutes, ret_access.minutes
            ),
            destination_transfer=self._transfer(out.destination, ret.origin),
            home_transfer=transfer(ret.destination, out.origin),
            access=(out_access, ret_access),
        )

    # -- orchestration --------------------------------------------------------------

    def run(self) -> SearchResult:
        started = time.monotonic()
        out_grid, ret_grid = self.sweep()
        combos = self.combine(out_grid, ret_grid)
        if self.refine(out_grid, ret_grid, combos):
            combos = self.combine(out_grid, ret_grid)
        self.stats.candidates = len(combos)

        trips: dict[tuple[object, ...], Trip] = {}
        tried: set[Candidate] = set()
        for _round in range(MAX_VERIFY_ROUNDS):
            if self._aborted:
                break
            batch = self.select(combos, self.config.candidates, CANDIDATES_PER_DATES, skip=tried)
            if not batch:
                break
            tried.update(batch)
            for trip in self.verify(batch):
                if trip.key not in trips or trip.price < trips[trip.key].price:
                    trips[trip.key] = trip
            if self._enough(trips, combos, tried):
                break
        self._fill_leave_buckets(trips, combos, tried)
        if self.stats.refine_failed and not self.cancelled:
            self.stats.warn(
                f"{self.stats.refine_failed} of {self.stats.refine_tasks} refinement "
                "searches failed.",
                "refine_failed",
                failed=self.stats.refine_failed,
                total=self.stats.refine_tasks,
            )
        if self.stats.phase3_failed and not self.cancelled:
            self.stats.warn(
                f"{self.stats.phase3_failed} of {self.stats.phase3_tasks} flight lookups failed.",
                "lookups_failed",
                failed=self.stats.phase3_failed,
                total=self.stats.phase3_tasks,
            )

        all_trips = list(trips.values())
        self.stats.verified = len(all_trips)
        self.stats.seconds = time.monotonic() - started
        provider_requests = getattr(self.provider, "requests", None)
        if provider_requests is not None:
            self.stats.provider_requests = int(provider_requests)
            self.stats.cache_hits = int(getattr(self.provider, "cache_hits", 0))
        variants = [v for t in all_trips for v in (t, *t.alternatives)]
        best_by_leave: dict[int, Trip] = {}
        for v in sorted(variants, key=lambda t: t.price):
            best_by_leave.setdefault(v.leave.total, v)
        best_value = min(variants, key=lambda t: (t.price_per_24h, t.price), default=None)
        return SearchResult(
            trips=self.rank(all_trips, sort=self.config.sort)[: self.config.top],
            best_by_leave=dict(sorted(best_by_leave.items())),
            best_value=best_value,
            plan=self.plan,
            stats=self.stats,
            leave_checks=self._leave_checks(combos, tried),
        )

    @staticmethod
    def _leave_counts(trips: dict[tuple[object, ...], Trip]) -> set[int]:
        return {v.leave.total for t in trips.values() for v in (t, *t.alternatives)}

    def _fill_leave_buckets(
        self,
        trips: dict[tuple[object, ...], Trip],
        combos: Sequence[Candidate],
        tried: set[Candidate],
    ) -> None:
        """One extra verification round for leave counts with no trip yet.

        The main rounds verify the overall cheapest candidates, which can leave
        some leave counts (e.g. exactly 3 days) unexplored. This round spends at
        most ``--candidates`` more candidates, split across the empty buckets,
        on each bucket's cheapest unverified candidates.
        """
        if self._aborted:
            return
        found = self._leave_counts(trips)
        missing = [n for n in range(self.config.leave + 1) if n not in found]
        if not missing:
            return
        share = max(1, self.config.candidates // len(missing))
        batch: list[Candidate] = []
        for n in missing:
            pool = [c for c in combos if _may_cost(c, n) and c not in tried and c not in batch]
            batch += self.select(pool, share, CANDIDATES_PER_DATES)
        if not batch:
            return
        tried.update(batch)
        for trip in self.verify(batch):
            if trip.key not in trips or trip.price < trips[trip.key].price:
                trips[trip.key] = trip

    def _leave_checks(
        self, combos: Sequence[Candidate], tried: set[Candidate]
    ) -> dict[int, LeaveCheck]:
        checks: dict[int, LeaveCheck] = {}
        for n in range(self.config.leave + 1):
            verified = sum(1 for c in tried if _may_cost(c, n))
            open_left = [c.total for c in combos if _may_cost(c, n) and c not in tried]
            checks[n] = LeaveCheck(verified, min(open_left) if open_left else None)
        return checks

    def _enough(
        self,
        trips: dict[tuple[object, ...], Trip],
        combos: Sequence[Candidate],
        tried: set[Candidate],
    ) -> bool:
        """Stop verifying once there are ``top`` trips and no unverified candidate
        (by its phase-1 estimate) could undercut the last of them."""
        ranked = self.rank(list(trips.values()))
        if len(ranked) < self.config.top:
            return False
        cutoff = ranked[self.config.top - 1].price
        next_up = next((c for c in combos if c not in tried), None)
        return next_up is None or next_up.total >= cutoff

    @staticmethod
    def rank(
        trips: Sequence[Trip], sort: str = "price", per_dates: int = RESULTS_PER_DATES
    ) -> list[Trip]:
        """Order trips for display, at most ``per_dates`` per (outbound, return) date pair.

        ``price`` ranks trips by total price (their cheaper-in-leave alternatives
        stay attached). ``value`` (price per 24 h at the destination) and ``leave`` (fewest leave
        days, then price) rank every variant as a trip of its own.
        """
        if sort == "price":
            ordered = sorted(trips, key=lambda t: (t.price, t.leave.total, t.start))
        else:
            variants = [replace(v, alternatives=()) for t in trips for v in (t, *t.alternatives)]
            if sort == "value":
                ordered = sorted(variants, key=lambda t: (t.price_per_24h, t.price, t.start))
            elif sort == "leave":
                ordered = sorted(variants, key=lambda t: (t.leave.total, t.price, t.start))
            else:
                raise ValueError(f"unknown sort order {sort!r}")
        shown: list[Trip] = []
        per: dict[tuple[date, date], int] = defaultdict(int)
        for trip in ordered:
            key = (trip.start, trip.inbound.departure.date())
            if per[key] >= per_dates:
                continue
            per[key] += 1
            shown.append(trip)
        return shown
