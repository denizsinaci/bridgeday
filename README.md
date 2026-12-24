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
public holiday. Getting to the airport counts too: a three-hour drive to
Memmingen adds its cost to the price and moves the after-work departure time.
bridgeday estimates this from the distance, and you can give your own values
with `--home-access`. Each trip also shows how many hours you actually get at
the destination.

It is a standalone command-line tool with an optional form in your browser
(`bridgeday ui`). It runs on your machine, needs no API key, and has no AI or
natural-language layer. The web UI and the HTML report are available in
English, Turkish and German.

## Contents

- [Install](#install)
- [Supported countries](#supported-countries)
- [Examples](#examples)
- [Web UI](#web-ui)
- [HTML report](#html-report)
- [Languages and airport names](#languages-and-airport-names)
- [How leave days are counted](#how-leave-days-are-counted)
- [Time at the destination](#time-at-the-destination)
- [Open-jaw and ground connections](#open-jaw-and-ground-connections)
- [How the search works](#how-the-search-works)
- [All options](#all-options)
- [Config file](#config-file)
- [Limitations](#limitations)
- [Disclaimer](#disclaimer)
- [Development](#development)

## Install

### Windows and Mac: one line

You don't need Python or anything else beforehand. The line installs
bridgeday together with its own Python and opens the [web UI](#web-ui) in your
browser, in your computer's language (English, Turkish or German; English for
any other).

**Windows 10 / 11:** open the Start menu, type `PowerShell`, press Enter,
paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/denizsinaci/bridgeday/main/install.ps1 | iex
```

**Mac:** press Cmd + Space, type `Terminal`, press Enter, paste this line and
press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/denizsinaci/bridgeday/main/install.sh | sh
```

Next time, double-click **bridgeday** on your desktop. Keep the window that
opens with it open while you use the page. To update, run the line again.

The scripts ([install.ps1](install.ps1), [install.sh](install.sh)) need no
administrator rights and don't change your PATH or any settings. They put
everything (about 170 MB, with Python and [uv](https://docs.astral.sh/uv/),
which downloads it) in one folder. To uninstall, delete the `bridgeday` file
on the desktop and that folder:

- Windows: `%LOCALAPPDATA%\Programs\bridgeday`
- Mac: `~/Library/Application Support/bridgeday`

### With pipx: for the command line, and for Linux

This gives you the `bridgeday` command in every terminal. It needs Python 3.10
or newer, Git and [pipx](https://pipx.pypa.io/), which installs command-line
tools in their own environment so they don't interfere with anything else.

**1. Install pipx** (once), with the line for your system:

| System | Command |
| --- | --- |
| macOS ([Homebrew](https://brew.sh)) | `brew install pipx && pipx ensurepath` |
| Windows | `py -m pip install --user pipx && py -m pipx ensurepath` |
| Debian / Ubuntu Linux | `sudo apt install pipx && pipx ensurepath` |

Then close and reopen your terminal so the `bridgeday` command is found.

**2. Install bridgeday:**

```bash
pipx install git+https://github.com/denizsinaci/bridgeday.git
```

**3. Try it:**

```bash
bridgeday --help
```

To update to the latest version later:

```bash
pipx upgrade bridgeday
```

**For developers**, from a clone of this repository:

```bash
git clone https://github.com/denizsinaci/bridgeday.git
cd bridgeday
pipx install .            # or: pip install -e ".[dev]" in a virtual environment
```

The only runtime dependencies are
[`flights`](https://pypi.org/project/flights/) (fli), `typer`, `rich`,
`pydantic`, `holidays` and `platformdirs`.

## Supported countries

`--to` accepts any country code or airport list, and bridgeday works for any
destination with scheduled flights. For these 31 countries it can search the
**whole country in one request per date**, which is fast:

| | | | |
| --- | --- | --- | --- |
| AL Albania | AT Austria | BE Belgium | BG Bulgaria |
| CH Switzerland | CY Cyprus | CZ Czechia | DE Germany |
| EG Egypt | ES Spain | FI Finland | FR France |
| GB United Kingdom | GR Greece | HR Croatia | HU Hungary |
| IE Ireland | IS Iceland | IT Italy | MA Morocco |
| ME Montenegro | MT Malta | NL Netherlands | NO Norway |
| PL Poland | PT Portugal | RO Romania | SE Sweden |
| TN Tunisia | TR Türkiye | US United States | |

Any other country (for example DK Denmark, which Google didn't answer for in
testing) is searched as **lists of up to 10 airports**: one request per group
of airports per date. That gives the same kind of results but takes more
requests and longer; `--dry-run` shows how many. Specific airports
(`--to AGP,ALC`) are always searched that way. The fast country search relies
on undocumented Google identifiers; see
[About fli](#about-fli-notes-for-developers).

Public holidays work for every country the
[`holidays`](https://pypi.org/project/holidays/) package knows, independent of
this list.

## Examples

The query above, run on 11 December 2026. It takes about 1½ minutes with an
empty cache, and about a second once the answers are cached. Getting to
Nuremberg airport is estimated at about 20 minutes and nothing; the other home
airports at €27–37 and 2½–3½ hours each way, which keeps all ten results in
Nuremberg.

```text
From NUE (+ MUC, KLV, STR, ERF, FMM, MHG, FRA within 200 km)  to ES (42 airports)
Departing 2027-01-01 – 2027-03-31  ·  up to 2 leave days  ·  2–6 nights  ·  holidays DE-BY
Weekday holidays: Fri 1 Jan New Year's Day; Wed 6 Jan Epiphany; Fri 26 Mar Good Friday; Mon 29 Mar Easter Monday
Workday rules: work ends 17:00, 90 min check-in · back home by 08:30 · leave home from 06:00
Home access, each way (~ = estimated from distance to NUE): NUE ~€0/~20 min, MUC ~€27/~2h35, KLV ~€30/~2h50, STR
~€32/~3h00, ERF ~€32/~3h00, FMM ~€35/~3h15, MHG ~€36/~3h20, FRA ~€37/~3h25
Open-jaw: home return to the departure airport · destination ≤ 300 km apart

Re-searched one by one: SVQ, VLC, PMI, ALC, AGP

 #  Price  When                     There  Leave  Route
─────────────────────────────────────────────────────────────────────────────────────────────
 1    €60  Fri 15 Jan → Sun 17 Jan   38 h      1  NUE 13:25 → PMI | PMI 06:10 → NUE
 2    €60  Fri 29 Jan → Mon 1 Feb    80 h      2  NUE 10:00 → ALC | ALC 20:50 → NUE
 3    €67  Fri 19 Feb → Sun 21 Feb   32 h      0  NUE 19:40 → PMI | PMI 06:10 → NUE
 4    €69  Sat 13 Feb → Tue 16 Feb   69 h      2  NUE 21:10 → AGP | AGP 21:00 → NUE
 5    €75  Fri 26 Feb → Tue 2 Mar    82 h      2  NUE 19:40 → PMI | PMI 07:50 → NUE
 6    €79  Fri 29 Jan → Mon 1 Feb    70 h      2  NUE 17:25 → VLC | ALC 20:50 → NUE (~175 km)
 7    €84  Sat 27 Feb → Tue 2 Mar    66 h      2  NUE 11:45 → BCN | BCN 07:20 → NUE
 8    €85  Fri 26 Feb → Tue 2 Mar    72 h      2  NUE 19:40 → PMI | PMI 21:55 → NUE (1 stop)
 9    €99  Sun 21 Feb → Tue 23 Feb   48 h      2  NUE 10:20 → ALC | VLC 15:10 → NUE (~175 km)
10   €100  Sun 14 Feb → Tue 16 Feb   57 h      2  NUE 06:20 → SVQ | AGP 21:00 → NUE (~195 km)
Prices include home access and destination transfers (estimates: ~). --wide shows flights, access, transfers and
alternatives.

Best with 0 leave days: €67 · Fri 19 Feb → Sun 21 Feb · NUE → PMI → NUE
Best with 1 leave day: €60 · Fri 15 Jan → Sun 17 Jan · NUE → PMI → NUE
Best with 2 leave days: €60 · Fri 29 Jan → Mon 1 Feb · NUE → ALC → NUE
Best value: €17.94 per 24 h there · 80 h there for €60 · Fri 29 Jan → Mon 1 Feb · NUE → ALC → NUE · 2 leave
```

Prices are totals: both flights, getting to and from your home airports, and
the ground transfer for open-jaw trips. **There** is the time you get at the
destination. The routes are clickable links to the Google Flights booking
page in terminals that support links.

The default table adapts to your terminal: one line per trip when it fits
(about 110 columns), otherwise each trip's route goes on its own indented line
underneath, so it reads cleanly down to about 70 columns. **Leave** is the
number of leave days. `--wide` (`-w`) shows the full table instead (about 200
columns): which days are leave days, flight numbers, airlines and per-leg
prices, the access cost and time, the ground transfer's distance, time and
cost, the price per 24 hours there, and pricier flights that would save a
leave day (`or €65 with 0 days`).

The summary under the table names the cheapest trip for each number of leave
days. Each count gets its own candidates verified, so a 3-day trip is found
even when the top 10 are all 2- and 4-day trips. "nothing found" means every
candidate for that count was checked; "not checked" means the request limit
ran out first (raise `--candidates` to check more).

If no weekday public holiday falls in the departure window, the header says
so and names the nearest ones, e.g. `No weekday holidays in this window;
nearest: Good Friday, Easter Monday (26–29 Mar).`

More examples:

```bash
# A long weekend in Portugal or Italy in May, no leave at all, nonstop only
bridgeday --from MUC --to PT,IT --months 2027-05 --leave 0 --max-stops 0

# Specific airports, at least 60 hours there, best price per 24 h on the ground first
bridgeday --from FRA,HHN --to AGP,ALC,VLC --months 2027-04..2027-06 \
          --leave 3 --min-hours 60 --sort value

# Your own access times instead of the estimates; work ends at 16:30
bridgeday --from NUE --home-radius 200 --to ES --months 2027-01..2027-03 --leave 2 \
          --home-access NUE=5:30,FMM=35:180,MUC=15:60 --work-end 16:30

# Fly home to a different home airport (up to 250 km away) or from a
# different Spanish airport up to 400 km from the one you landed at
bridgeday --from NUE --home-radius 200 --to ES --months 2027-02 --leave 1 \
          --home-ground-km 250 --dest-ground-km 400

# I work Tuesday to Saturday and already have 15 Feb off
bridgeday --from BER --to GR --months 2027-02..2027-03 --leave 1 \
          --workdays tue-sat --extra-days-off 2027-02-15

# Machine-readable output
bridgeday --config bridgeday.toml --format json > trips.json
bridgeday --config bridgeday.toml --format csv  > trips.csv

# Also open an HTML report in the browser (or write it to a file with --html PATH)
bridgeday --config bridgeday.toml --html

# See what would be searched (airports, dates, number of requests), without searching
bridgeday --from NUE --home-radius 200 --to ES --months 2027-01..2027-03 --leave 2 --dry-run
```

## Web UI

```bash
bridgeday ui
```

opens a search form in your browser instead of the command line: home
airports, destination (countries and/or airports), departure window, leave
days and whose public holidays count, plus an **Advanced** section for the
home radius, minimum hours there, end of the workday, stops, open-jaw limits
and sorting. Airport and country fields suggest as you type, by code, city,
airport or country name, in any of the three languages and without caring
about accents: `münchen`, `munich`, `sabiha`, `istanbul`, `ispanya` and
`spanien` all work.

![The bridgeday web UI: search form with Nuremberg as home airport and Spain as destination, and the search plan shown before searching](docs/ui-form.png)

**Check the plan** shows which airports and dates would be searched and
roughly how many requests that takes, without searching. Mistakes are marked
next to their field, with the same rules as the command line. **Search**
shows the phase and the number of requests as it goes, and can be cancelled.
The result is the [HTML report](#html-report), in the page:

![Search results in the web UI: the HTML report for Nuremberg to Spain, with the recent searches on the right](docs/ui-results.png)

Finished searches are listed under **Recent searches**, so you can run one
again (answers still in the cache are not fetched again) or load it back into
the form to change it. The list and your language are stored next to the
flight cache (on macOS `~/Library/Caches/bridgeday/ui/`).

The server listens on 127.0.0.1 only, on a free port, and stops with Ctrl-C
in the terminal or **Quit** in the page. Every session has a random token
that comes in the URL bridgeday opens; requests without it are refused, as are
requests from other sites. It uses only Python's standard library, loads
nothing from the internet, and sends nothing anywhere except the flight
searches themselves.

| Option | Default | Meaning |
| --- | --- | --- |
| `--port` | 0 | Port to listen on; 0 = any free port |
| `--no-browser` | | Print the URL without opening the browser |
| `--verbose`, `-v` | | Log details to the terminal |

## HTML report

`--html` writes the results as a web page as well and opens it in your
browser; the terminal output stays the same. `--html trips.html` writes it to
that file instead, without opening it. In a config file, `html = true` (or
`html = "trips.html"`).

![HTML report for the query above: search summary, best trip per leave count, filters, and trip cards with a day-by-day timeline](docs/report.png)

Each trip gets a card with a **timeline**, one square per day from departure
to return: weekends, public holidays (hover for the name), workdays that cost
no leave because you fly out in the evening or are back before work, and the
leave days you take. The caption says what that buys, e.g. "2 leave days → 4
days away". The card also lists both flights (times, airline, flight numbers,
stops, a Google Flights link each), the cost of getting to the airports and of
any ground transfer, and pricier options that save a leave day. Above the
cards are the search summary, the best trip per number of leave days, and
filters for price, leave days, hours there and airports, with sorting.

The page is a single file with everything inline. It loads nothing from the
internet, works offline, follows your system's light or dark mode, and links
only to Google Flights. Without `PATH` it is saved in a `reports` folder next
to bridgeday's flight cache (on macOS `~/Library/Caches/bridgeday/reports/`);
the path is printed after the search. It is built from the same data as
`--format json`.

## Languages and airport names

The web UI and the HTML report come in **English, Turkish and German**. The web
UI opens in your computer's language, or in English if it is another one. Switch
with **EN | TR | DE** at the top; the page changes at once, without searching
again, and remembers your choice. `--lang tr` (or `lang = "tr"` in TOML) sets
the language a report from the command line opens in. Dates, prices, the
leave-day explanations and the messages follow the language ("Fri 15 Jan" /
"15 Oca Cum" / "Fr., 15. Jan."; "€60" / "60 €"), and so do city and country
names where a translation is known ("München", "Mailand", "İspanya").
Public holidays are named in the language when the
[holidays](https://pypi.org/project/holidays/) package has the names for that
country (German names for German holidays, Turkish for Turkish), otherwise in
English. The terminal output stays in English.

Airports are shown as **city – airport (code)**, such as "Istanbul – Sabiha
Gökçen (SAW)", "Milan – Bergamo (BGY)" or "Barcelona – Girona (GRO)", and as
"City (CODE)" where space is tight, with the full name on hover. Names come
from a curated list (`bridgeday/data/airport_names.toml`) covering every
airport bridgeday uses in the 31 supported countries plus the main airports
of the rest of Europe and the Mediterranean, using the city
travellers know rather than the airport's town ("Milan", not "Orio al Serio").
Other airports fall back to the OurAirports name. `--wide` uses the same
names in the terminal table.

## How leave days are counted

The model: on a workday you work until `--work-end` (default 17:00), then
travel to the airport, then need `--checkin-buffer` minutes there (default
90) before your flight leaves. If the flight leaves earlier than that, you
take that day off. On the way back you need to be home by `--arrive-before`
(default 08:30) to start work, otherwise that day is a leave day too.

The cost and travel time between your door and each home airport come from
`--home-access`: `FMM=35:180` means Memmingen costs €35 each way and is 180
minutes from your door. For every home airport you don't list, including the
`--from` airport itself, bridgeday **estimates** them from the straight-line
distance *d* to your first `--from` airport, which it takes as where you live:

- road distance ≈ *d* × 1.3
- time = road km at 80 km/h + 20 minutes, rounded to 5 minutes
- cost = 0.15 per road km, rounded (in `--currency`; meant as euros)

So the `--from` airport itself is ~20 minutes and free, and an airport 180 km
away is ~3h15 and ~€35 each way. Estimated values are marked with `~` in the
header and the Access column. They assume you drive; for a train or bus,
give your own values.

For an outbound flight leaving home airport **A** on date **D1** at time
**T1**, and a return flight landing at home airport **B** on date **D2** at
time **T2** (both local times, as printed on the ticket):

1. **Free days** are weekends (days not in `--workdays`, default Mon–Fri),
   public holidays for `--country-holidays`/`--state`, and your
   `--extra-days-off`.
2. Every **workday strictly between D1 and D2** costs 1 leave day.
3. **D1**, if a workday, costs nothing when
   `T1 − access time to A − check-in buffer ≥ work end`, otherwise 1 day.
   With the defaults and the ~20 minutes estimated for your `--from` airport
   that is a departure at 18:50 or later.
4. **D2**, if a workday, costs nothing when
   `T2 + access time from B ≤ arrive-before`, otherwise 1 day.
5. On **any** day, flights leaving before `--earliest-start` (default 06:00)
   plus the access time to A are skipped: you can't get there in time.
6. A trip is valid when it costs at most `--leave` days, lasts between
   `--min-nights` (default 2) and `--max-nights` nights, and contains at least
   one free day in `[D1, D2]`.

So with `--leave 0` an early Friday flight is simply not an option; with
`--leave 1` it is, and costs you the Friday.

Examples with Monday–Friday workdays, the default times and 0 minutes to the
airport (`--home-access NUE=0:0`):

| Trip | Leave days |
| --- | --- |
| Fri 18:45 → Sun 21:00 | 0 |
| Fri 17:45 → Sun 21:00 | 1 (Friday: you'd need to leave work at 16:15) |
| Thu 19:00 → Tue 08:00 | 2 (Friday and Monday) |
| Sun 23:10 → lands Mon 01:20 | Monday is free: you are home before 08:30 |
| Tue 19:00 → Thu 07:45 around Wed 6 Jan 2027 in Bavaria | 0 (Epiphany is a holiday) |

And with `--home-access FMM=35:180` (3 hours to Memmingen):

| Trip from/to FMM | Leave days | Access cost |
| --- | --- | --- |
| Fri 21:30 → Sun 21:00 | 0 (17:00 + 3 h + 90 min = 21:30) | €70 |
| Fri 20:00 → Sun 21:00 | 1 (Friday) | €70 |
| Sat 08:30 → … | not possible (06:00 + 3 h = 09:00) | |
| … → lands Mon 07:00 | 1 (home at 10:00) | |

The access cost is added to every trip's price, for both directions, so a €20
flight from an airport that costs €35 each way to reach ranks as €90. The
**Access** column shows the cost and the time each way.

Only dates and wall-clock times are compared, so daylight-saving changes and
time zones need no special handling. Nights are counted from the outbound
departure date to the return departure date. Public holidays come from the
[`holidays`](https://pypi.org/project/holidays/) package; if you give no
`--country-holidays`, the country of your first home airport is used.

Without `--state`, only **nationwide** holidays count, and bridgeday prints a
note saying so. Many holidays are regional: in Germany, Epiphany (6 January)
is a holiday in Bavaria (`--state BY`) but not in Berlin. Add `--state` with
your region's code (e.g. `BY`, `NW`, `BE`) to include them.

`--start`/`--end` bound the **departure** day; the return may fall up to
`--max-nights` after `--end`.

## Time at the destination

The **There** column shows the hours between landing and the return flight's
departure, which is the time you actually get. A Saturday-late to Monday-early
trip and a Friday-evening to Sunday-evening trip both span three calendar
days, but one gives you 30 hours and the other 47. Below it is the total price
per 24 hours there.

- `--min-hours 40` drops trips with less time than that at the destination.
- **Best value** in the summary, and `--sort value`, use the price per 24
  hours at the destination, not per calendar day away.

Hours are computed from the local clock times on the tickets. An open-jaw trip
across a time-zone border (into Spain, home from Portugal) or over a
daylight-saving change can be off by an hour.

## Open-jaw and ground connections

Every trip is two one-way tickets, so the return can start from a different
airport than the one you flew into, and land at a different home airport than
the one you left from. bridgeday allows this when the two airports are:

- in the same **ground group** (same landmass), and
- within an estimated **road distance**: `--dest-ground-km` at the
  destination (default 300 km) and `--home-ground-km` at home (default **0**:
  you come back to the airport you left from, where your car is).

The road distance is the straight-line distance × 1.3, rounded to 5 km, the
same figure the table shows. Both limits compare against it, so
`--dest-ground-km 175` allows Valencia → Alicante (~175 km) and
`--dest-ground-km 170` doesn't.

A transfer at the destination uses the same estimate as home access (see
[How leave days are counted](#how-leave-days-are-counted)): road km at 80
km/h plus 20 minutes, and 0.15 per road km. For Valencia → Alicante that is
~2h30 and ~€26. The cost is **added to the trip's price** (and to the ranking),
and the time is **taken off the hours at the destination**; a trip whose return
leaves before you could get there, or with less than `--min-hours` left, is
dropped. The wide table's Ground column shows it, e.g.
`VLC → ALC ~175 km` / `~2h30, ~€26`. A transfer at home (with
`--home-ground-km`) has no separate cost: getting home from the return airport
is already that airport's access cost.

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

   Those area searches return only a sample of itineraries (see
   [Limitations](#limitations)), so bridgeday then **refines** the most
   promising airports: for the 5 destination airports with the cheapest trips
   so far (`--refine-airports`), it runs one more search per direction from
   your home airports to just that airport, on the dates of its 3 cheapest
   candidate trips. That costs up to 30 more requests and catches connections
   the country search left out (in testing, Munich → Málaga showed as €286 in
   the country search and €114 in the narrower one).
2. **Combine.** In memory, pair every outbound day price with every return day
   price whose airports are ground-connected, whose length fits, and whose
   best-case leave cost fits your budget, adding the home-access cost. Keep the
   cheapest 40 (`--candidates`), at most 3 per pair of dates so the results
   span different weekends.
3. **Verify.** For each leg of those candidates, fetch the full list of
   flights for that route and day, try every outbound × return combination,
   drop flights you can't reach (`--earliest-start` + access time), compute
   the exact leave cost from the real times, and keep the cheapest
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
- Whole-country searches use **Google place IDs** (Knowledge Graph IDs such as
  `/m/06mkj` for Spain), hard-coded in
  [`fli_provider.py`](bridgeday/providers/fli_provider.py). **These are not a
  documented interface.** They were found by trying them against the live
  site, which accepted 31 of them (Denmark's returned nothing and is left
  out), and Google can stop accepting them, or change what they cover, at any
  time without notice. bridgeday guards against the obvious failure: a country
  search that returns nothing at all for the whole window is redone airport by
  airport, with a warning. A place ID that silently returns *fewer* results
  would go unnoticed, apart from the refinement step above. If you suspect
  this, compare with `--sweep airports`.
- fli's public models cannot express place IDs, so bridgeday encodes those
  searches itself and uses fli's page transport and row decoder
  (`fli.search._tfs`, `fli.search._decoders`), which are internal modules.
  If a future fli moves them, bridgeday falls back to airport-list searches
  through fli's public `SearchFlights` API (slower: one request per group of
  10 airports per date). Countries without a verified place ID (see
  [Supported countries](#supported-countries)) are always searched that way. `--sweep airports` forces it.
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
| `--min-nights`, `--max-nights` | 2, leave + 4 | Trip length |
| `--min-hours` | 0 | Minimum hours at the destination |
| `--home-access` | estimated | Per home airport: `FMM=35:180` = €35 each way, 180 min |
| `--work-end` | 17:00 | End of your workday |
| `--checkin-buffer` | 90 | Minutes at the airport before departure |
| `--arrive-before` | 08:30 | Be home by this on a workday to start work |
| `--earliest-start` | 06:00 | Never leave home before this |
| `--workdays` | mon-fri | Your working days |
| `--extra-days-off` | | Dates and ranges you already have off |
| `--home-ground-km` | 0 | Open-jaw at home, estimated road km: 0 = return to the departure airport |
| `--dest-ground-km` | 300 | Open-jaw at the destination, estimated road km |
| `--max-stops` | 1 | Stops per direction (0–2) |
| `--currency`, `--adults` | EUR, 1 | Pricing |
| `--top`, `--format`, `--sort` | 10, table, price | Output; `--sort value` = price per 24 h there |
| `--wide`, `-w` | | Full table (~200 columns) instead of the compact one (~120) |
| `--html [PATH]` | | Also write an HTML report: alone, to the cache folder and open it; with PATH, there without opening |
| `--lang` | en | Language the HTML report opens in: `en`, `tr` or `de` |
| `--config` | | TOML file with any of the above |
| `--dry-run` | | Show the plan and request count, then stop |
| `--sweep` | auto | `country` or `airports` (see above) |
| `--refine-airports` | 5 | Destination airports re-searched one by one (0 = off) |
| `--candidates`, `--workers` | 40, 4 | Search effort |
| `--cache-ttl`, `--no-cache`, `--clear-cache` | 6 h | Cache control |
| `--update-airports` | | Download fresh OurAirports data |

Exit codes: 0 with results, 1 when nothing fits, 2 for invalid input.
`--depart-after` and `--max-ground-km` from version 1.0 were replaced by
`--work-end` and `--home-ground-km`/`--dest-ground-km`; using them prints a
hint.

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
work-end = "17:00"
arrive-before = "08:30"
max-stops = 1

[home-access]                # cost each way : minutes from your door
NUE = "5:30"
FMM = "35:180"
MUC = { cost = 15, minutes = 60 }
```

TOML tables must come after the plain keys, so keep `[home-access]` at the
end (or write it inline: `home-access = { FMM = "35:180" }`).

```bash
bridgeday --config bridgeday.toml --leave 1   # override one value
```

## Limitations

- **Calendar prices are a sample.** A search covering many airports returns
  a limited set of Google's top itineraries for that date (typically 10–60),
  not every flight between every pair. Cheap direct flights (what you want for a cheap getaway) show up
  reliably; pricier connections may be missing or overpriced in phase 1.
  The refinement step re-searches the best dates of the 5 most promising
  airports, and every candidate is re-checked with a complete single-route
  search in phase 3, but a trip whose legs never surfaced in phase 1 cannot
  be found. Use `--sweep airports`, a higher `--refine-airports` or fewer
  destination airports for a more thorough search.
- **Country search relies on undocumented Google place IDs** (see the fli
  notes above). They can break without notice.
- **Prices are for the search moment** and exclude checked bags, seat
  selection and other extras. Low-cost carriers dominate the cheapest results.
- **Open-jaw trips are two separate tickets.** There is no connection
  protection. The ground transfer's distance, time and cost are estimates
  from the straight-line distance (× 1.3, by car at 80 km/h, 0.15 per km),
  not routes or timetables.
- **Open-jaw at home** (out from Nuremberg, back to Memmingen; off unless you
  set `--home-ground-km`) means getting back to your car from another airport.
  The access cost and time are taken from each airport's own `--home-access`.
- **Leave rules are simplified**: the same work hours for every workday, one
  access time per airport (no rush hour, no timetable for the train or bus),
  and the check-in buffer is the same for every airport. Half days off are
  not modelled.
- **Access estimates are rough**: straight-line distance × 1.3 by car at
  80 km/h, measured from your first `--from` airport rather than your address,
  and 0.15 per km whatever the currency. Use `--home-access` for anything that
  matters, especially public transport and parking.
- Airports come from OurAirports; only airports marked large or medium with
  scheduled service are used when expanding a country or a radius.
- Readable names for US regional airports were generated from OurAirports and
  only checked in bulk, not one by one.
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
  report.py         HTML report (one pane per language)
  ui.py             bridgeday ui: local server, form validation, search jobs
  names.py          readable airport and country names, autocomplete
  i18n/             en.json, tr.json, de.json and the formatting helpers
  data/             airports.csv (OurAirports, public domain), ground_groups.toml,
                    airport_names.toml, countries.toml, report and UI assets
```

Another data source can be added by implementing the `FlightProvider` protocol
in `bridgeday/providers/base.py` (`flights()` for one day, `day_prices()` for a
range; set `max_airports_per_side = 1` if it only handles single routes).

## License

MIT, see [LICENSE](LICENSE). Airport data from [OurAirports](https://ourairports.com/data/)
(public domain).
