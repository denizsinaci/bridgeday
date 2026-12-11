# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- `--home-access AIRPORT=COST:MINUTES,...` (also a `[home-access]` TOML table):
  door-to-airport cost and time per home airport. The cost is added to every
  trip, both directions, and shown in a new Access column; the time moves the
  after-work departure and before-work arrival thresholds.
- `--earliest-start` (default 06:00): flights leaving before this plus the
  access time are skipped on any day.
- `--checkin-buffer` (default 90 minutes).
- Phase-1 refinement (`--refine-airports`, default 5): the best dates of the
  most promising destination airports are searched again from the home
  airports to just that airport, which finds connections the whole-country
  search misses.
- JSON and CSV include `flight_price` and `access_cost`.

### Changed

- **Breaking:** `--depart-after` is replaced by `--work-end` (default 17:00).
  A workday departure is free when it leaves at or after work end + access
  time + check-in buffer (18:30 with the defaults and no access time, instead
  of 17:30). `--arrive-before` now applies to the time you are home (landing +
  access time).
- **Breaking:** `--max-ground-km` is split into `--home-ground-km` (default 0:
  return to the airport you left from) and `--dest-ground-km` (default 300).
  The old flags and TOML keys print a hint.
- `--min-nights` defaults to 2.

### Fixed

- The CLI help test failed on GitHub Actions, where Typer forces coloured
  output.

## [1.0.0] - 2026-12-11

First public release.

### Added

- `bridgeday` command: cheapest short getaways that fit a leave-day budget,
  around weekends and public holidays.
- Leave-day accounting from real flight times: evening departures
  (`--depart-after`) and early returns (`--arrive-before`) cost no leave;
  public holidays per country and subdivision (`--country-holidays`, `--state`),
  custom workdays and personal days off.
- Open-jaw trips (fly into one airport, home from another) at the destination
  and at home, limited to airports connected by land (`--max-ground-km`), with
  islands and exclaves kept apart by a curated `ground_groups.toml`.
- Destinations by country code or airport list; home airports within a radius.
- Three-phase search: calendar sweep, in-memory combination, verification with
  real flights, including pricier flights that save a leave day.
- Whole-country searches: one request per date and direction instead of one
  per airport pair (31 countries verified).
- On-disk cache with a 6-hour default TTL, rate limiting, and an early stop
  when Google keeps refusing requests.
- Output as a Rich table, JSON or CSV; `--sort price|value|leave`; summary of
  the best trip per number of leave days and the best price per day away.
- TOML config files (`--config`), `--dry-run` plan preview, `--clear-cache`,
  `--update-airports`.
- Bundled trimmed OurAirports data (public domain).
