# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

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
