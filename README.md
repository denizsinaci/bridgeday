# bridgeday

Find the cheapest short getaway that makes the most of weekends and public
holidays, given how many days of leave you are willing to take.

> "I live near Nuremberg, I want to go somewhere in Spain between January and
> March, and I can take at most 2 days off."

```bash
bridgeday --from NUE --home-radius 200 --to ES \
          --start 2027-01-01 --end 2027-03-31 --leave 2 \
          --country-holidays DE --state BY
```

bridgeday searches every possible departure day, pairs outbound and return
flights (including **open-jaw** trips: fly into Valencia, home from Alicante),
counts the **leave days** each trip really costs from the flight times, and
shows the cheapest trips that fit your budget. Trips don't have to be
Friday to Monday: Thursday evening to Tuesday morning, or Tuesday evening to
Thursday around a mid-week holiday, are all fine. What matters is how many
leave days the trip costs, and that it covers at least one weekend day or
public holiday.

It is a standalone command-line tool. It runs on your machine, needs no API
key, and has no AI or natural-language layer.

## Contents

- [Install](#install)
- [Examples](#examples)
- [How leave days are counted](#how-leave-days-are-counted)
- [Open-jaw and ground connections](#open-jaw-and-ground-connections)
- [How the search works](#how-the-search-works)
- [All options](#all-options)
- [Config file](#config-file)
- [Limitations](#limitations)
- [Disclaimer](#disclaimer)
- [Development](#development)

## Install

Requires Python 3.10 or newer.

```bash
pipx install .            # from a clone of this repository
bridgeday --help
```

`pip install .` in a virtual environment works too. The only runtime
dependencies are [`flights`](https://pypi.org/project/flights/) (fli),
`typer`, `rich`, `pydantic`, `holidays` and `platformdirs`.

## Examples

The query above, run on 11 December 2026 (abridged). It took 66 seconds with an
empty cache; running it again took half a second.

```text
From NUE (+ MUC, KLV, STR, ERF, FMM, MHG, FRA within 200 km)  to ES (42 airports)
Departing 2027-01-01 – 2027-03-31  ·  up to 2 leave days  ·  1–6 nights  ·  holidays DE-BY
Weekday holidays: Fri 1 Jan New Year's Day; Wed 6 Jan Epiphany; Fri 26 Mar Good Friday; Mon 29 Mar Easter Monday

 # Price  When                     Leave           Outbound                       Return                         Ground
 1   €39  Fri 15 Jan → Sat 16 Jan  1 day           FMM 06:15 → ALC 08:40          ALC 09:00 → FMM 11:25          —
          1 night                  Fri 15          FR2409 Ryanair · direct · €18  FR2408 Ryanair · direct · €21
 2   €40  Fri 15 Jan → Sat 16 Jan  1 day           FMM 06:15 → ALC 08:40          VLC 12:10 → FMM 14:25          ALC → VLC
          1 night                  Fri 15          FR2409 Ryanair · direct · €18  FR1849 Ryanair · direct · €22  ~175 km by land
 5   €46  Sat 30 Jan → Sun 31 Jan  0 days          FMM 09:20 → VLC 11:35          ALC 15:00 → FMM 17:25          VLC → ALC
          1 night                                  FR1848 Ryanair · direct · €22  FR2408 Ryanair · direct · €24  ~175 km by land
 …

Best with 0 leave days: €46 · Sat 30 Jan → Sun 31 Jan · FMM → VLC…ALC → FMM
Best with 1 leave day: €39 · Fri 15 Jan → Sat 16 Jan · FMM → ALC → FMM
Best with 2 leave days: €44 · Thu 14 Jan → Sat 16 Jan · NUE → VLC…ALC → FMM
Best value: €13.25/day · 4 days for €53 · Fri 29 Jan → Mon 1 Feb · NUE → VLC…ALC → NUE · 2 leave
```

Flight numbers in the table are clickable links to the Google Flights booking
page in terminals that support links. When a pricier flight would save a leave
day, the table adds a line such as `or €65 with 0 days`.

More examples:

```bash
# A long weekend in Portugal or Italy in May, no leave at all, nonstop only
bridgeday --from MUC --to PT,IT --months 2027-05 --leave 0 --max-stops 0

# Specific airports, longer trips, prefer the best price per day away
bridgeday --from FRA,HHN --to AGP,ALC,VLC --months 2027-04..2027-06 \
          --leave 3 --min-nights 3 --sort value

# I work Tuesday to Saturday and already have 15 Feb off
bridgeday --from BER --to GR --months 2027-02..2027-03 --leave 1 \
          --workdays tue-sat --extra-days-off 2027-02-15

# Machine-readable output
bridgeday --config bridgeday.toml --format json > trips.json
bridgeday --config bridgeday.toml --format csv  > trips.csv

# See what would be searched (airports, dates, number of requests), without searching
bridgeday --from NUE --home-radius 200 --to ES --months 2027-01..2027-03 --leave 2 --dry-run
```

## How leave days are counted

For an outbound flight leaving home on date **D1** at time **T1**, and a
return flight landing at home on date **D2** at time **T2** (both local times,
as printed on the ticket):

1. **Free days** are weekends (days not in `--workdays`, default Mon–Fri),
   public holidays for `--country-holidays`/`--state`, and your
   `--extra-days-off`.
2. Every **workday strictly between D1 and D2** costs 1 leave day.
3. **D1**, if a workday, costs nothing when the outbound leaves at or after
   `--depart-after` (default 17:30), otherwise 1 day.
4. **D2**, if a workday, costs nothing when the return lands at or before
   `--arrive-before` (default 08:30), otherwise 1 day.
5. A trip is valid when it costs at most `--leave` days, lasts between
   `--min-nights` and `--max-nights` nights (at least one), and contains at
   least one free day in `[D1, D2]`.

Examples with Monday–Friday workdays:

| Trip | Leave days |
| --- | --- |
| Fri 18:00 → Sun 21:00 | 0 |
| Fri 09:00 → Sun 21:00 | 1 (Friday: leaves before 17:30) |
| Thu 18:00 → Tue 08:00 | 2 (Friday and Monday) |
| Sun 23:10 → lands Mon 01:20 | Monday is free: the return lands before 08:30 |
| Tue 19:00 → Thu 07:45 around Wed 6 Jan 2027 in Bavaria | 0 (Epiphany is a holiday) |

Only dates and wall-clock times are compared, so daylight-saving changes and
time zones need no special handling. Nights are counted from the outbound
departure date to the return departure date. Public holidays come from the
[`holidays`](https://pypi.org/project/holidays/) package; if you give no
`--country-holidays`, the country of your first home airport is used (without
regional holidays: add `--state` for those).

`--start`/`--end` bound the **departure** day; the return may fall up to
`--max-nights` after `--end`.

## Open-jaw and ground connections

Every trip is two one-way tickets, so the return can start from a different
airport than the one you flew into, and land at a different home airport than
the one you left from. bridgeday allows this when the two airports are:

- in the same **ground group** (same landmass), and
- within `--max-ground-km` of each other in a straight line (default 300 km).

The table shows a rough road distance (straight line × 1.3).

Ground groups come from [`bridgeday/data/ground_groups.toml`](bridgeday/data/ground_groups.toml):
islands such as Mallorca, Tenerife (TFS + TFN), Sardinia, Sicily, Crete,
Corsica, Madeira, each Azores island, Cyprus and Malta are their own groups,
mainland airports of continental European countries share one group (so
Nuremberg and Karlovy Vary are connected), and anything not listed defaults to
"the mainland of its country". Corrections and additions are welcome.

## How the search works

1. **Calendar sweep.** For every date that could start or end a valid trip
   (a Tuesday departure can never fit 0 leave days, so it is skipped), fetch
   the one-way flights from your home airports to the destination and back.
   Google accepts several airports, or a whole country, in one search, so this
   costs **one request per date and direction**: about 140 requests for the
   example above, instead of one per airport pair and date (8 home × 42
   Spanish airports would be ~47,000).
2. **Combine.** In memory, pair every outbound day price with every return day
   price whose airports are ground-connected, whose length fits, and whose
   best-case leave cost fits your budget. Keep the cheapest 40 (`--candidates`),
   at most 3 per pair of dates so the results span different weekends.
3. **Verify.** For each leg of those candidates, fetch the full list of
   flights for that route and day, try every outbound × return combination,
   compute the exact leave cost from the real times, and keep the cheapest
   combination per leave cost. A slightly pricier evening flight that saves a
   leave day is shown as an alternative. If fewer than `--top` trips survive,
   the next 40 candidates are verified (up to three rounds).

Answers are cached on disk for 6 hours (`--cache-ttl`, `--no-cache`,
`--clear-cache`), so re-running the same or a similar query is nearly free.
Requests run 4 at a time (`--workers`) with at least 0.35 s between request
starts, well under fli's own 10 requests/second limit. If Google keeps refusing
requests, bridgeday stops early, keeps what it has cached and tells you.

**Please keep request volumes low.** This uses Google's website, not a public
API. Use `--dry-run` to see how many requests a search needs, avoid very long
windows (the maximum is 186 days), and don't run searches in a loop.

### About fli (notes for developers)

bridgeday talks to Google Flights through
[fli](https://github.com/punitarani/fli) (MIT), which needs no API key. A few
things work differently in fli 0.11 from what older documentation suggests:

- `SearchDates` no longer uses Google's calendar endpoint (it now needs a
  browser-generated signature). It fetches **one full search page per date**,
  so a "cheapest price per day" sweep costs as many requests as there are days.
  bridgeday therefore doesn't use `SearchDates`; it searches one page per date
  for many airports at once, which yields the same day prices plus real flight
  times.
- One search accepts **up to 10 airports per side** (in testing, 12 was refused).
- Whole-country searches use Google's place IDs (for example `/m/06mkj` for
  Spain), which fli's public models cannot express. bridgeday encodes those
  searches itself and uses fli's page transport and row decoder
  (`fli.search._tfs`, `fli.search._decoders`), which are internal modules.
  If a future fli moves them, bridgeday falls back to airport-list searches
  through fli's public `SearchFlights` API (slower: one request per group of
  10 airports per date). Countries without a verified place ID (currently
  everything except 30 European and nearby countries plus the US) are always
  searched that way. `--sweep airports` forces it.
- Google Flights booking links come from fli's `build_flight_booking_url`.

## All options

Run `bridgeday --help` for the full list. The most important ones:

| Option | Default | Meaning |
| --- | --- | --- |
| `--from` | (required) | Home airport(s): `NUE` or `NUE,MUC` |
| `--home-radius` | 0 | Also use commercial airports within this many km |
| `--to` | (required) | Country code (`ES`), airports (`AGP,ALC`), or a mix (`ES,LIS`) |
| `--start`, `--end` / `--months` | (required) | Departure window: dates, or `2027-01..2027-03` |
| `--leave` | (required) | Maximum leave days |
| `--country-holidays`, `--state` | home country | Public holidays, e.g. `DE` + `BY` |
| `--min-nights`, `--max-nights` | 1, leave + 4 | Trip length |
| `--depart-after` | 17:30 | Leaving at/after this on a workday is free |
| `--arrive-before` | 08:30 | Landing at/before this on a workday is free |
| `--workdays` | mon-fri | Your working days |
| `--extra-days-off` | | Dates and ranges you already have off |
| `--max-ground-km` | 300 | Open-jaw distance limit |
| `--max-stops` | 1 | Stops per direction (0–2) |
| `--currency`, `--adults` | EUR, 1 | Pricing |
| `--top`, `--format`, `--sort` | 10, table, price | Output |
| `--config` | | TOML file with any of the above |
| `--dry-run` | | Show the plan and request count, then stop |
| `--sweep` | auto | `country` or `airports` (see above) |
| `--candidates`, `--workers` | 40, 4 | Search effort |
| `--cache-ttl`, `--no-cache`, `--clear-cache` | 6 h | Cache control |
| `--update-airports` | | Download fresh OurAirports data |

Exit codes: 0 with results, 1 when nothing fits, 2 for invalid input.

## Config file

Any option can live in a TOML file; flags on the command line win. See
[`bridgeday.example.toml`](bridgeday.example.toml):

```toml
from = ["NUE"]
home-radius = 200
to = "ES"
months = "2027-01..2027-03"
leave = 2
country-holidays = "DE"
state = "BY"
depart-after = "17:30"
arrive-before = "08:30"
max-stops = 1
```

```bash
bridgeday --config bridgeday.toml --leave 1   # override one value
```

## Limitations

- **Calendar prices are a sample.** A search covering many airports returns
  a limited set of Google's top itineraries for that date (typically 10–60),
  not every flight between every pair. Cheap direct flights (what you want for a cheap getaway) show up
  reliably; pricier connections may be missing or overpriced in phase 1.
  Every candidate is re-checked with a complete single-route search in phase 3,
  but a trip whose legs never surfaced in phase 1 cannot be found. Use
  `--sweep airports` or fewer destination airports for a more thorough search.
- **Prices are for the search moment** and exclude checked bags, seat
  selection and other extras. Low-cost carriers dominate the cheapest results.
- **Open-jaw trips are two separate tickets.** There is no connection
  protection, and the ground transfer (time and cost) is up to you; distances
  are straight-line estimates, not routes.
- **Open-jaw at home** (out from Nuremberg, back to Memmingen) means getting
  back to your car or home from another airport.
- **Leave rules are simplified**: the same `--depart-after`/`--arrive-before`
  for every workday, and no travel time to or from the airport.
- Airports come from OurAirports; only airports marked large or medium with
  scheduled service are used when expanding a country or a radius.
- Results depend on an unofficial interface that can change or stop working
  at any time.

## Disclaimer

bridgeday is a hobby project for **personal use**. It is **not affiliated with,
endorsed by, or connected to Google**. It uses Google Flights through
[fli](https://github.com/punitarani/fli), an unofficial library that reads the
public Google Flights website. Results may be **incomplete, outdated or
wrong**. Prices exclude bags and other extras. Open-jaw trips are **separate
one-way tickets with no connection protection**. Always **verify flights,
prices and conditions with the airline before booking**. Please keep request
volumes low and respect Google's terms of service.

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest                 # unit tests, no network (a fake provider serves fixtures)
pytest -m live         # two real requests to Google Flights
ruff check . && ruff format --check . && mypy bridgeday
python scripts/update_airports.py   # refresh the bundled airport list
```

Layout:

```
bridgeday/
  cli.py            Typer app, Rich output
  config.py         flags + TOML, validation (pydantic)
  calendar.py       workdays, holidays, leave-cost calculation
  airports.py       OurAirports data, country/radius lookups, ground groups
  providers/
    base.py         FlightProvider protocol, caching, rate limiting
    fli_provider.py Google Flights via fli
  search.py         the three-phase search engine
  cache.py          SQLite cache with TTL
  models.py         Leg, Trip, LeaveBreakdown, ...
  output.py         table / JSON / CSV rendering
  data/             airports.csv (OurAirports, public domain), ground_groups.toml
```

Another data source can be added by implementing the `FlightProvider` protocol
in `bridgeday/providers/base.py` (`flights()` for one day, `day_prices()` for a
range; set `max_airports_per_side = 1` if it only handles single routes).

## License

MIT, see [LICENSE](LICENSE). Airport data from [OurAirports](https://ourairports.com/data/)
(public domain).
