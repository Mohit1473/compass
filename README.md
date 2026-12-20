# Compass

An AI agent for Victorian train commuters (Metro and V/Line). Ask *"Will I make it from Glenferrie to
Flinders Street by 9?"* and Compass checks the timetable, live train positions and
delays, disruptions and how late that line usually runs, then answers with a chance of
arriving on time, the reasons and the next best option.

Every number it gives comes from data, not from the language model.

**Status: in development.** Phase 1 (timetable, station search, journeys and live data)
is done, now covering Metro and V/Line together. Phase 2 (delay history and on-time
odds) is built; the odds sharpen as the collector gathers more days.

## Run it

Needs Python 3.11 or later.

```
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

**Build the timetable** from the public GTFS download (the PTV GTFS zip from
data.vic.gov.au, unzipped). Point it at the download folder and it builds Metro
(folder `2`) and V/Line (folder `1`) together:

```
python -m compass.build path\to\gtfs
```

**Plan a trip:**

```
python -m compass "Glenferrie" "Flinders St"
python -m compass footscray anzac --at 08:30 --date 2026-12-21
python -m compass "deer park" richmond --at 07:30     # V/Line, then Metro
```

**Add live data:** get a free key from the
[Transport Victoria Open Data Portal](https://opendata.transport.vic.gov.au) (My Account →
Profile → API tokens), copy it, then run `python -m compass.setkey`. It reads the key
from the clipboard and saves it to `.env`, which is never committed. Then:

```
python -m compass.probe                           # checks the live feed works
python -m compass "Glenferrie" "Flinders St" --live
```

**Collect delay history** (Phase 2): leave this running in its own terminal. It polls
the Metro and V/Line feeds once a minute and stores each train's delay at each stop.

```
python -m compass.collect          # Ctrl+C to stop
python -m compass.history          # what has been collected so far
```

**On-time odds** from that history (needs a few days of collection first):

```
python -m compass "Glenferrie" "Flinders St" --at 08:10 --by 09:00
python -m compass.odds station "Flinders St" --line Belgrave --at 08:30
python -m compass.odds backtest    # predict the last day from the days before
```

**Tests:** `python -m unittest discover -s tests` (112 tests, no network or key needed)

## What's built so far

- **Timetable for Metro and V/Line together:** 321 stations, about 54,000 trips and
  880,000 stop times in a local SQLite database, built in about 4 seconds. The two
  networks share station IDs, so changing between them at Southern Cross, Footscray
  or Sunshine just works; their clashing service IDs are kept apart. It handles
  trains past midnight, public holidays, replacement buses and daylight-saving days.
- **Station search** that copes with typos, "St" for "Street" and everyday names
  like "the city", and refuses weak guesses ("airport" finds nothing rather than
  "Aircraft").
- **Journeys with up to two changes**, keeping only options no other option beats.
  Two-change trips (common from V/Line towns and outer suburbs) change first at an
  interchange, and are only searched when nothing simpler leaves within 30 minutes,
  so city trips stay fast. Changing between Metro and V/Line allows 5 minutes.
- **"Same train continues", proven from the data:** Metro Tunnel trains split into two
  trip numbers at Town Hall; Compass treats them as one train only when both trips
  share the timetable's block ID (the physical train), never by guessing from times.
- **Live data** for both networks from Transport Victoria's GTFS Realtime feeds, each
  with its own rate limit (if one network's feed is down, the other still works): delays, cancellations and
  skipped stops, with 30-second caching, rate limiting and a fallback to the last good
  copy. Disruption text is treated as untrusted input from the start.
- **Live-to-timetable matching** that survives timetable versions. The live feed often
  runs on a newer version than the published download (`02-FKN--80-T3-4960` live vs
  `02-FKN--1-T3-4960` in the file), so trains are matched on line, pattern and train
  number, then confirmed by checking the scheduled times agree. On a first live run,
  116 of 119 trains matched this way and none exactly.
- **Delay collector:** records the live feed's delay for every train at every stop,
  for both networks, once a minute (2 calls a minute, far under the limit of 24 per
  feed). Each stop keeps the latest reading with its scheduled time, so the history
  can be checked against the timetable. Unlinked trains are kept but marked, and
  cancellations and skipped stops are stored as such, never as huge delays. A failing
  feed is logged and retried; collection never stops on its own.
- **On-time odds** worked out from real outcomes only: a stop's delay counts if the
  feed's last reading came when the train had reached it (297 of 298 on the first
  night). The model searches from this train at this station down to the whole
  network at that time of day, uses the first group with at least 20 trips, and
  shrinks it toward the next broader group so a few lucky trips can't claim "never
  late". Every answer names its group and sample size; with too little history it
  says so. Times are grouped into five bands and weekday / Saturday / Sunday, with
  trains before 3 am counted as the previous night's service. A backtest scores it
  against "the timetable is always right" and the network average (Brier score).
- **Safe key handling:** keys live only in `.env`; nothing prints, logs or echoes them,
  and error messages from the server are shown with the key blanked out.

## Roadmap

| Phase | |
|---|---|
| 1 | Timetable, station search, journeys, live data ✅ |
| 2 | Delay history and the chance of arriving on time ✅ (collecting data) |
| 3 | The agent: Gemini with tools, answers grounded in data |
| 4 | Evaluation: accuracy, hallucination and prompt-injection tests |
| 5 | Web app, deployed live |

## Data

Timetable and live data: Transport Victoria, under Creative Commons Attribution 4.0.
