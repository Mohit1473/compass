# Compass: technical reference

The [README](../README.md) is the overview. This page has every command and how each
part works, in the order the project was built.

## Every command

Needs Python 3.11 or later.

```
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

**Build the timetable** from the public GTFS download (the PTV GTFS zip from
data.vic.gov.au, unzipped). Point it at the download folder and it builds Metro
(folder `2`), V/Line (folder `1`) and trams (folder `3`) together, leaving out days
already past and anything more than six weeks ahead (rebuild weekly):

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

**Suburbs** ("I live in Point Cook"): every Victorian suburb, from the Australian
Bureau of Statistics, saved in the repository as `compass/suburbs.csv`, so it works
offline and a server build never depends on the ABS being up. To refresh it (two
requests; it waits and tries again when the service is busy):

```
python -m compass.places download
python -m compass.places "Point Cook"          # nearest stations
git add compass/suburbs.csv                    # commit it with the code
```

**Day out places** (museums, beaches, parks, markets and more near every stop, from
OpenStreetMap): saved in the repository as `compass/pois.tsv`. Refresh it with the
timetable, by hand: it's one request to the public Overpass API, which is meant for
people rather than automated builds (it waits and tries again when the server is busy):

```
python -m compass.pois download
python -m compass.pois "Williamstown"          # what's a short walk from a station
git add compass/pois.tsv                       # commit it with the code
```

**Chat with Compass** (Phase 3): save a free Groq key (console.groq.com, no card) with
`python -m compass.setkey groq` and, as a backup, a free Gemini key (Google AI Studio)
with `python -m compass.setkey gemini`. Then:

```
python -m compass.agent --check                 # tests each AI key and times it
python -m compass.agent                         # chat; type quit to stop
python -m compass.agent --ask "I'm at Deer Park, can I be in Richmond by 8:30?"
python -m compass.agent --no-ai --ask "deer park to richmond by 8:30"   # no AI
```

**Evaluation** (Phase 4, trams added later): 63 questions scored automatically; see
[evaluation/README.md](evaluation/README.md).

```
python -m evaluation.run --no-ai     # rule-based baseline
python -m evaluation.run --limit 15  # with the AI (resumes where it stopped)
python -m evaluation.report          # results table -> evaluation/results.md
```

**Web app** (Phase 5): a chat page with journey cards, on your own computer:

```
python -m compass.web            # then open http://localhost:8000
```

**Put it online:** see [deploy.md](deploy.md) (Render, free). On a server,
`python -m compass.build --download` fetches PTV's timetable and builds it in one step.

**Tests:** `python -m unittest discover -s tests` (no network or key needed)

## How each part works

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
- **"Same train continues", proven from the data:** in the timetable, Metro trains
  often change trip number mid-journey (at Town Hall in the Metro Tunnel, and at
  Flinders Street for trains from Southern Cross towards Richmond). Compass treats them
  as one train only when both trips share the timetable's block ID (the physical
  train), and doesn't count staying on as a change. Without this, Deer Park to
  Richmond looked like a two-change trip and the search offered one train an hour
  instead of every 15–20 minutes.
- **Deadlines on busy and long trips:** for "by 9", the search starts 30 minutes
  before and steps back by the trip's travel time only when nothing makes it, then
  pages forward, so it always reaches the true latest train (Flinders Street to
  Richmond: 08:56; Craigieburn to Pakenham: 06:50).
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
  late". Every group matches the time of day and kind of day (a quiet Sunday night says
  nothing about a weekday peak), and chances show as "under 1%" or "over 99%", never
  0% or 100%. Every answer names its group and sample size; with too little history it
  says so. Times are grouped into five bands and weekday / Saturday / Sunday, with
  trains before 3 am counted as the previous night's service. A backtest scores it
  against "the timetable is always right" and the network average (Brier score).
- **The agent (an LLM with tools):** the model reads the question and writes the reply,
  but it can only get facts through five read-only tools: `find_station`,
  `plan_trip` (with live delays, history odds and the chance of making a deadline),
  `next_departures`, `nearest_stations` and `line_status`. Every number in a tool result is already
  written out ("08:34", "12 min", "94%") so the model repeats rather than computes.
- **Any Victorian suburb:** "I live in Point Cook" finds the nearest stations (Williams
  Landing, Aircraft, Hoppers Crossing) from the ABS centre point of every suburb and
  locality, with straight-line distances labelled as such. Names shared by two towns
  (Ascot near Ballarat and near Bendigo) make Compass ask which one. The list is
  downloaded once, so nothing users type is sent to a lookup service.
- **A numbers guard:** before a reply is shown, every time, percentage, duration,
  platform and count in it is checked against that turn's tool results ("8:34 am"
  matches 08:34; "8:34 pm" doesn't). A reply that fails gets one retry with the bad
  numbers named; if it fails again, Compass shows the tool results itself.
- **Prompt-injection defences:** service-alert text (written by someone else) reaches
  the model only under `untrusted_alert_text`, capped, with a rule never to follow
  it; tools are read-only with validated, length-limited arguments; unknown tools are
  refused; at most 4 model calls per question.
- **Two AI providers with automatic failover:** Groq (gpt-oss-120b) answers first; if
  it is busy or out of free quota, the same question goes to Gemini Flash (and Compass
  stays with Gemini for that conversation). Groq came first after testing: replies in
  about a second, where Gemini's free tier took 5–67 s and was often overloaded.
  Compass picks the newest Gemini Flash the key offers, with its Lite version as the
  first backup, then older ones; a model that doesn't answer within 30 s is left at once,
  and one Google has retired for new keys (2.5 Flash, since 2026) is skipped without
  counting against the limit of two switches. `GEMINI_MODEL` pins a model.
  Compass keeps the conversation in one internal shape and converts it for each provider (Gemini's format, or the "chat completions" format
  with tool-call ids used by Groq and Mistral), so a chat can switch providers mid-way.
  Mistral is supported too, but since November 2026 its free plan has no API access
  (requests return HTTP 402), so it isn't in the default order. `--model` pins one model.
- **Works without the AI:** if both AIs are busy, out of free quota or not set up,
  simple questions ("X to Y at 8:10 by 9") are answered straight from the data.
- **Privacy:** only the trip question and train data are sent to the AI. On the free
  tiers, providers may use prompts to improve their products, so don't type personal
  details into the chat.
- **Safe key handling:** keys live only in `.env`; nothing prints, logs or echoes them,
  and error messages from the server are shown with the key blanked out.

- **The web app:** one page and a small JSON API, standard library only (no web
  framework). Answers come with journey cards drawn as a strip map of the route in
  each line's own colour (from the timetable data), showing changes, "stay on"
  continuations, platforms and which train is the latest that makes a deadline.
  Each visitor gets their own conversation for 30 minutes. Limits keep a public demo
  inside the free AI tiers: 12 questions per visitor per 10 minutes, and 2 AI answers
  a minute overall; past that, the rule-based reader answers from the timetable and
  the API reports which one answered. Security: a strict Content-Security-Policy (no
  inline scripts), everything on the page built with `textContent` (an answer can't
  inject code), a fixed list of
  served files, a 4 KB request limit, cards built only from listed fields, generic
  error messages, and logs that record no visitor addresses or questions. Fonts:
  Atkinson Hyperlegible, made for low-vision readers (SIL Open Font License).

- **Trams.** PTV's tram feed (folder `3`) has no parent stations, so the two stops
  across the road from each other, which share a name ("Glenferrie Rd/Wattletree Rd
  #45"), become one place: about 1,600 stops become about 990 places. Newer releases
  give city stops a parent named number-first ("11-Collins St/Swanston St"); the build
  rewrites it the way the stops are named ("Collins St/Swanston St #11"), so both
  styles give the same names. Routes are named "Route 96".
  The feed repeats every trip for every day (157,000 trips, 7.2 million stop times), so
  the build fingerprints each day's trips while streaming the file and stores each
  distinct day once (in one release, 35 days became 15), with `service_alias` and `trip_alias` tables
  mapping the repeats (and the live feed's daily trip IDs) to the stored copy; with
  `since`, days already past are skipped, and with `until`, days more than six weeks
  ahead (`KEEP_DAYS` in build.py; newer releases run three months ahead). Trains benefit
  too. Result: 200 to 500 MB for everything, depending on how many distinct days the
  release has (Christmas and New Year each have their own), built in under a minute
  with a peak of 160 MB of memory.
- **Walking links.** Places within 250 m of each other (a tram stop and a station, or
  two corners of one intersection) get a walk: straight line × 1.3 for real streets, at
  1.2 m/s, plus a minute. About 1,800 links. A change can include a walk (the change time
  allows for it, and a walk is never "stay on the same train"), and a trip that starts
  or ends by tram can begin or end with a walk to the nearest two stops, or to the
  nearest train station within a walk (RMIT's stop is 211 m from Melbourne Central:
  a walk, not a one-stop tram ride). Two pairs of train stations are linked too, where
  the Metro Tunnel meets the other lines: Flinders Street and Town Hall, Melbourne
  Central and State Library. Interchanges ("hubs") stay train stations, so busy
  city tram stops don't slow every search.
- **Finding tram stops.** Street names match in any order ("Swanston St/Collins St"
  finds "Collins St/Swanston St #11"), streets typed in PTV's order win between two
  stops at one corner, train stations still win their own names, and a suburb's name
  inside a street's ("St Kilda" in "St Kilda Rd") goes to the suburb instead, which
  uses its nearest station, or its nearest tram stop when that is within 800 m and the
  station is more than 1.5 km away. Two stops at one corner (one on each street's
  line) count as one place, not a question. A bare street ("Collins Street", "Sydney
  Rd") uses its tram stops: those further than 700 m from the rest are another stretch
  of the same name (left out, and said so); the stop used is the nearest to the other
  end of the trip, from a train station the nearest one a short walk from a station,
  and for departures the one with the most routes. Choosing by distance needs no extra
  searches, which matters on a free server's tenth of a CPU.
- **The visitor's location.** The page sends it (rounded to 3 decimals, about 100 m)
  only after the visitor taps "Use my location" and the browser asks them; the server
  checks it's in Victoria and keeps it in that visitor's conversation, never in logs.
  The AI is told only that a location was shared and passes "my location"; the agent
  replaces that with "@lat,lon" just before calling Compass's tools, so coordinates
  never reach Groq or Gemini. The tools use the nearest stop within 5 km; when a tram
  stop is nearest and a train station is within 1.2 km, a trip is planned from both,
  counting the walk, and the better one kept. The page allows geolocation for itself
  only (`Permissions-Policy: geolocation=(self)`).
- **One panel for trips and questions.** The bottom of the page has From and To boxes
  like a maps app (with a swap button and Leave now / Leave at / Arrive by) and, under
  them, a box for asking in your own words. Go sends whichever is filled in: the boxes
  alone become an ordinary question ("Deer Park to Richmond by 09:00 tomorrow"); a typed
  question goes with what the boxes say (place names only, 60 characters each, and the
  time chosen), so "will I make it?" means that trip. The AI is told the boxes; the
  rule-based reader plans them at the time asked, or the time chosen. Places and times
  named in the question win. After an answer the trip folds into one line with "Edit
  trip", so the answers keep most of the screen (about a fifth of it for the panel).
  Suggestions come from `GET /api/places?q=`: train stations, then suburbs (at most
  three), then tram stops, ranked by names starting with the text, then a word starting
  with it, then close spellings ("rokbak" finds Rockbank). A suburb named like a station
  is the station, and tram stop numbers are left off. It reads names already in memory,
  never the database or the AI, so suggestions take a few milliseconds and never wait
  behind a question being answered; each visitor may look up 400 times in 10 minutes.
- **The network map.** On a wide screen the chat takes the left of the page and a map
  of every train line and tram route fills the rest; on a phone it opens from an
  answer's "Show on map". A handle between them shares the width (drag it, or focus
  it and use the arrow keys; a double-click resets it). The chat keeps 25 to 60% of the
  width, and the choice is remembered in that browser only (localStorage). After every
  answer, Explore and Day out included, the bottom panel folds to one line, so it never
  covers the answer; Explore's answer has its own "Within" slider for that. A handle on
  the panel's yellow edge folds or opens it whenever you like (tap, drag down or up, or
  the arrow keys), and a "Latest answer" button appears when the newest question is
  scrolled out of sight. When no station is reached in time, Explore says when the first
  train leaves instead of "0 stations". On short
  screens (a laptop at 125%) the heading is smaller, so the chat starts higher. It's drawn from the timetable, not map tiles: when the
  timetable is built, each line's stretches between neighbouring stops are saved
  (`segments`, one pass in trip order, about 5 seconds), and `GET /api/network` sends
  them with the stations (about 190 KB, once per visit). Express trains' stretches
  past stations they don't stop at are left off (`neighbours_only`: a stretch is
  dropped when the line also runs through the stations in between, at most 1.25
  times as far), so Box Hill doesn't connect straight to East Richmond. It zooms
  with +/− and Fit, the scroll wheel, a drag or a pinch; station names appear when
  zoomed in, tram stops when closer still. A planned trip is drawn along its line.
- **Explore: everywhere you can go.** From one place and a time, `POST /api/explore`
  finds how soon every train station can be reached, in one pass over the trains
  leaving in the next 90 minutes (a connection scan, about 0.3 seconds), with the
  planner's change times: 2 minutes, 5 between Metro and V/Line, none when the same
  train carries on under a new number. The minutes count from the time chosen, the wait
  included, and match the trip planner's earliest arrival. The page then colours the
  map in 15-minute bands, and the "Within" slider only recolours it, without asking
  again. Tapping a station (on the map or in the list) plans that trip in Get there.
  A start at a tram stop or suburb uses the nearest train station within a walk.
- **Day out: a place to spend the day.** `POST /api/dayout` plans the trip there, lists
  OpenStreetMap's named places a walk from where you arrive (or from a station nearby,
  saying which is closer), and the trains home. How long you're staying sets the walk
  and the list: 2 hours, about 12 minutes' walk and up to 6 places; half a day, 20
  minutes and 9 (the default); a full day, 30 minutes and 12, with up to 3 parks; and
  the trains home are after that time. When there's little to see (fewer than three
  sights, not counting plain parks), it says so and suggests up to three stations with
  more, reached from the same start in about the same time (one per area, so the city
  counts once). A full day also suggests "One stop on": up to two stations a train ride
  of 15 minutes or less further, with their best places (Deer Park: Sunshine, 9 minutes,
  for Village Cinemas, the pool and the library). Places are grouped by the water, things
  to see, museums and galleries, things to do (cinemas, theatres, pools, bowling,
  libraries, playgrounds), parks and gardens, shopping and markets (shopping centres
  too), and food and drink (cafés and restaurants: two, three or four by stay). Cafés,
  restaurants and playgrounds are saved only within 1.1 km of a stop, and like plain
  parks they don't count as a reason for a day out on their own (at most four of each; the many small "... Reserve"
  parks, nearly half of all those saved, only when there's no other park). "Further
  afield" (half and full days) adds up to four sights beyond the walk, up to 4 km away (Sovereign Hill,
  a botanic garden), museums, zoos and botanic gardens first, with the straight-line
  distance only: they're a longer walk or a local bus, which Compass doesn't plan.
  Sights are saved up to 4 km from a stop for this; plain parks up to 2.2 km. For a suburb it goes to the station near its centre, else the
  tram stop there (St Kilda). Only facts from the map are shown: the kind of place,
  whether it charges entry, and opening hours when they're in a simple form read for
  certain (days, times, "the 2nd Sunday"); anything else (public holidays, months,
  sunrise) gives no hours rather than a guess. A market on one Sunday of the month
  says so ("open the 2nd Sunday of the month, 9 am–2 pm"). The OpenStreetMap credit is
  in the map's corner (and at the end of the answer on phones, where the map is closed). Explore and Day out use a second
  timetable connection, so they never wait behind a question the AI is answering, and
  each visitor may run 40 in 10 minutes.
- **Live trams.** Yarra Trams' trip updates have no delay field (since 2025), so delays
  are worked out as predicted minus timetabled time, after mapping the live trip to its
  stored copy. The tram feeds refresh every 60 seconds and share the 24-calls-a-minute
  limit; the collector polls them once a minute with the trains.
- **Speed.** Onward rides from each change point are fetched once per search instead of
  once per departure, and deadline searches jump ahead by the quickest trip found.
  Ten mixed questions take about 6 seconds in total on a laptop (the slowest about 2 s),
  with the web app under 60 MB of memory.

## Built with

Python and its standard library (the planner, agent loop, AI clients and web server use
no framework), SQLite, GTFS and GTFS Realtime, the Groq and Gemini APIs over plain HTTPS,
and vanilla JavaScript. The page uses Atkinson Hyperlegible, a typeface designed for
low-vision readers. CI runs the tests, Bandit static analysis and pip-audit on every push.

## Data and licences

Timetable and live data: Transport Victoria, under Creative Commons Attribution 4.0.
Suburb centres: Australian Bureau of Statistics, ASGS Edition 3 Suburbs and Localities
(2021), under CC BY 4.0. Day out places: © OpenStreetMap contributors, under the Open
Database Licence (ODbL); `compass/pois.tsv` is a derived extract under the same licence. Fonts: Atkinson Hyperlegible, SIL Open Font License. Code:
Apache License 2.0.

## Design notes

- **Standard library first.** The only dependencies are `gtfs-realtime-bindings` (to
  read the live feed) and `tzdata`. The planner, the agent loop, both AI clients and
  the web server use only Python's standard library, so there is little to audit and
  nothing to keep patched beyond Python itself.
- **One internal conversation format.** Turns are stored in Gemini's shape and
  converted for chat-completions providers (Groq, Mistral), so a conversation can
  move between providers mid-way.
- **Checks in code, not just in the prompt.** The prompt asks the model to behave;
  the guards make sure. Two examples found by the evaluation: invented "stay on the
  same train" claims, and "tomorrow at 8:00" passed to the planner as a deadline.
