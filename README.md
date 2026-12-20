# Compass

An AI agent for Melbourne train commuters. Ask *"Will I make it from Glenferrie to
Flinders Street by 9?"* and Compass checks the timetable, live train positions and
delays, disruptions and how late that line usually runs, then answers with a chance of
arriving on time, the reasons and the next best option.

Every number it gives comes from data, not from the language model.

**Status: in development.** Phase 1 (timetable, station search, journeys and live data)
is done.

## Run it

Needs Python 3.11 or later.

```
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

**Build the timetable** from the Metro Trains part of the public GTFS download
(folder `2` inside the PTV GTFS zip from data.vic.gov.au):

```
python -m compass.build path\to\2\google_transit.zip
```

**Plan a trip:**

```
python -m compass "Glenferrie" "Flinders St"
python -m compass footscray anzac --at 08:30 --date 2026-12-21
```

**Add live data:** get a free key from the
[Transport Victoria Open Data Portal](https://opendata.transport.vic.gov.au) (My Account →
Profile → API tokens), copy it, then run `python -m compass.setkey`. It reads the key
from the clipboard and saves it to `.env`, which is never committed. Then:

```
python -m compass.probe                           # checks the live feed works
python -m compass "Glenferrie" "Flinders St" --live
```

**Tests:** `python -m unittest discover -s tests` (66 tests, no network or key needed)

## What's built so far

- **Timetable:** 227 stations, about 44,000 trips and 755,000 stop times in a local
  SQLite database. It handles trains past midnight, public holidays, train
  replacement buses and daylight-saving days.
- **Station search** that copes with typos, "St" for "Street" and everyday names
  like "the city".
- **Journeys with one change**, keeping only options no other option beats. It knows
  when a "change" is really the same train continuing, as Metro Tunnel trains do at
  Town Hall in the timetable data.
- **Live data** from Transport Victoria's GTFS Realtime feeds: delays, cancellations and
  skipped stops, with 30-second caching, rate limiting and a fallback to the last good
  copy. Disruption text is treated as untrusted input from the start.
- **Live-to-timetable matching** that survives timetable versions. The live feed often
  runs on a newer version than the published download (`02-FKN--80-T3-4960` live vs
  `02-FKN--1-T3-4960` in the file), so trains are matched on line, pattern and train
  number, then confirmed by checking the scheduled times agree. On a first live run,
  116 of 119 trains matched this way and none exactly.
- **Safe key handling:** keys live only in `.env`; nothing prints, logs or echoes them,
  and error messages from the server are shown with the key blanked out.

## Roadmap

| Phase | |
|---|---|
| 1 | Timetable, station search, journeys, live data ✅ |
| 2 | Delay history and the chance of arriving on time |
| 3 | The agent: Gemini with tools, answers grounded in data |
| 4 | Evaluation: accuracy, hallucination and prompt-injection tests |
| 5 | Web app, deployed live |

## Data

Timetable and live data: Transport Victoria, under Creative Commons Attribution 4.0.
