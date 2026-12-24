# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.3.0] - 2026-12-24

### Added

- One-line installers for Windows (`install.ps1`) and macOS (`install.sh`).
  They install bridgeday with its own Python in one folder, without
  administrator rights, Git or changes to PATH, put a `bridgeday` file on the
  desktop and open the web UI. Running the line again updates it.

### Changed

- The web UI opens in the computer's language if that is English, Turkish or
  German, otherwise in English. A language chosen in the page still wins.

## [1.2.0] - 2026-12-12

### Added

- `bridgeday ui`: a search form in your browser, served from 127.0.0.1 on a
  free port with a random per-session token (Ctrl-C or Quit stops it). Home
  airports and destinations with autocomplete by code, city, airport or
  country name in English, Turkish or German, accent- and case-insensitive;
  holiday country and region pickers; an Advanced section. Validation uses the
  same rules as the command line, with errors next to each field. A search
  plan (airports, dates, request count) before searching, live progress with
  cancel, the HTML report in the page, and recent searches that can be run
  again from the cache. Standard library only; nothing is loaded from the
  internet.
- English, Turkish and German for the web UI and the HTML report: an EN | TR
  | DE switch that changes the page at once and is remembered; localized
  dates, prices, leave-day explanations and messages; localized city and
  country names where known; holiday names from the `holidays` package in
  that language when it has them (else English). `--lang en|tr|de` (or
  `lang = ...` in TOML) picks the language a report opens in.
- Readable airport names everywhere a code used to stand alone: "Milan –
  Bergamo (BGY)", or "Milan (BGY)" with the full name on hover where space is
  tight, from a curated list covering all airports used in the 31 supported
  countries and the main airports of the rest of Europe and the
  Mediterranean, with an OurAirports fallback. Countries are shown by name.
  `--wide` uses the names too.

### Changed

- The HTML report contains one pane per language (about three times the
  size, still a single offline file).
- The terminal output stays in English; only `--wide` shows airport names.

## [1.1.0] - 2026-12-11

### Added

- `--html [PATH]` (or `html = true` / `html = "PATH"` in TOML): a
  self-contained HTML report next to the terminal output, opened in the
  browser or written to PATH. It shows the search summary, the best trip per
  leave count, client-side filters and sorting, and a card per trip with a
  day-by-day timeline (weekends, holidays, leave days, workdays that need no
  leave), flights with Google Flights links, access and transfer costs, and
  alternatives. No new dependencies; works offline; light and dark mode.
- `--format json` lists the weekday holidays in the window (or the nearest
  ones), each leave count's summary status, and the stats line.

## [1.0.0] - 2026-12-11

First release. Not yet published on PyPI; the changes made on GitHub before
then (home-airport access, time at the destination, ground transfers, split
ground limits, compact table) are folded into this entry.

### Added

- `bridgeday` command: cheapest short getaways that fit a leave-day budget,
  around weekends and public holidays.
- Leave-day accounting from real flight times. A workday departure is free when
  it leaves at or after `--work-end` + time to the airport + `--checkin-buffer`;
  a workday return is free when you are home by `--arrive-before`. Flights
  before `--earliest-start` + time to the airport are skipped. Public holidays
  per country and subdivision (`--country-holidays`, `--state`), custom
  workdays and personal days off.
- Home-airport access: cost (each way, added to the price) and travel time per
  home airport, given with `--home-access AIRPORT=COST:MINUTES` or a
  `[home-access]` TOML table, otherwise estimated from the distance to the
  first `--from` airport (road km ≈ straight line × 1.3, 80 km/h + 20 min,
  0.15 per road km). Shown in an Access column; estimates are marked `~`.
- Time at the destination (landing to return departure) in a There column,
  `--min-hours`, and "best value" / `--sort value` by price per 24 hours there.
- Open-jaw trips (fly into one airport, home from another), limited to
  airports connected by land within an estimated road distance (straight line
  × 1.3, as shown): `--dest-ground-km` (default 300) at the destination,
  `--home-ground-km` (default 0, i.e. return to the departure airport) at
  home. Destination transfers are costed like home access: the estimated
  cost is added to the price and the time taken off the hours there. Islands
  and exclaves are kept apart by a curated `ground_groups.toml`.
- Destinations by country code or airport list; home airports within a radius.
- Three-phase search: calendar sweep, in-memory combination, verification with
  real flights, including pricier flights that save a leave day.
- Whole-country searches: one request per date and direction instead of one
  per airport pair (31 countries, via undocumented Google place IDs), plus a
  refinement pass that re-searches the best dates of the most promising
  destination airports one by one (`--refine-airports`).
- On-disk cache with a 6-hour default TTL, rate limiting, and an early stop
  when Google keeps refusing requests.
- Output as a compact table that adapts to the terminal width (the route
  moves to its own line when a row doesn't fit), a full table (`--wide`), JSON
  or CSV; `--sort price|value|leave`. Verification keeps going while an
  unverified candidate could still beat the last listed trip.
- Summary of the best trip per number of leave days (each count gets its own
  candidates verified, and says "not checked" when the request limit ran
  out first) and the best value per 24 hours there.
- A hint naming the nearest weekday holidays when the departure window has
  none, and a note when `--country-holidays` is used without `--state`.
- TOML config files (`--config`), `--dry-run` plan preview, `--clear-cache`,
  `--update-airports`. The early option names `--depart-after` and
  `--max-ground-km` print a hint to their replacements.
- Bundled trimmed OurAirports data (public domain).
