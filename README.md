# Compass

[![CI](https://github.com/Mohit1473/compass/actions/workflows/ci.yml/badge.svg)](https://github.com/Mohit1473/compass/actions/workflows/ci.yml)

**Train and tram trips across Victoria, answered from the data, not made up.**

Compass is an AI agent for Metro, V/Line and Melbourne tram commuters. Ask *"I live in
Deer Park. How do I get to Richmond by 9 tomorrow?"* and it finds your nearest station,
plans the trip on the real timetable and live feeds, and tells you the latest train that
still gets you there. Trips can mix trains and trams, with the short walk between them.
The language model only words the answer: every time, platform and percentage comes from
a tool, and a guard checks each one before you see it.

**Live demo:** [compass-y753.onrender.com](https://compass-y753.onrender.com) (free hosting:
the first visit after a quiet spell takes about a minute while the server wakes up)

![Compass on a wide screen, planning Deer Park to Richmond by 9:00 am tomorrow: the chat shows the journey card with the latest train that makes it (8:04, V/Line to Southern Cross, then the Frankston line), the map beside it draws the trip along the real lines, and the trip is folded into one line at the bottom, ready for a follow-up](docs/screenshots/web-journey.png)

**Three ways to use it: Get there, Explore, Day out.**

![The bottom panel in each of its three modes. Get there: From Deer Park, To Richmond, arrive by 9:00 AM tomorrow, with a box to ask about the trip. Explore: From Glenferrie only, leave at 8:00 AM tomorrow, within 30 minutes. Day out: From Glenferrie, To Williamstown, leave at 10:00 AM tomorrow, for a full day](docs/screenshots/web-modes.png)

## How it works

1. **Fill in From and To, ask in your own words, or both.** The boxes suggest places as
   you type; the question can be anything from "I live in Point Cook, how do I get to
   Richmond by 9?" to "will I make it?" about the trip in the boxes, or a follow-up
   ("and the one after?").
2. **The model chooses tools.** It can only reach facts through five read-only tools:
   find a station, plan a trip, list departures, find the nearest stations to a
   suburb, and check a line's status.
3. **The tools answer from data.** The PTV timetable for Metro, V/Line and trams (about
   320 train stations and 990 tram stops, the next six weeks), about 1,800 short walking
   links between stops and stations, Transport Victoria's live GTFS Realtime feeds, a delay history Compass
   collects itself, the ABS list of every Victorian suburb, and OpenStreetMap's places
   to visit near each stop.
4. **Guards check the reply.** Every number must appear in that turn's tool results,
   and claims such as "stay on the same train" must be backed by the data. A reply that
   fails gets one retry; if it fails again, Compass writes the answer from the data itself.
5. **You get the answer and a journey card**: each option at a glance (*Belgrave ›
   walk 3 › Tram 5*) with an estimated myki fare, then a strip map in each line's own
   colours, with changes, platforms and the latest train that makes your deadline. Every line is named in
   words as well as colour, and an "i" button lists what each colour means, so the
   card works for colour-blind riders too.

```mermaid
flowchart LR
    Q[Your question] --> M[LLM: Groq gpt-oss-120b<br/>Gemini Flash as backup]
    M -->|tool calls| T[Five read-only tools]
    T --> D[(Timetable<br/>Metro, V/Line, trams)]
    T --> L[Live feeds]
    T --> H[(Delay history)]
    T --> S[(ABS suburbs)]
    T -->|facts, numbers written out| M
    M --> G{Guards:<br/>numbers and claims}
    G -->|pass| R[Answer + journey card]
    G -->|fail twice| F[Answer written<br/>from the data]
```

## What makes it different

- **Numbers you can trust.** The AI only words the answer. Every time, platform and
  percentage comes from the timetable or live data, and a check in code refuses any
  reply with a number the data doesn't back.
- **Trains, trams and the walk between them.** One trip can mix Metro, V/Line and
  trams, including the short walk at a change (*train to Melbourne Central, 3-minute
  walk, tram to Melbourne University*). Suburbs, streets and misspelt names all work.
- **"Use my location", privately.** Tap the button and Compass starts from your
  nearest station or tram stop, walk included. The location is never logged, never
  sent to the AI, and forgotten when you close the tab.
- **A map of the whole network.** Every train line and tram route, drawn from the
  timetable. **Explore** colours every station you can reach from yours in 15, 30, 45
  or 60 minutes, with a slider to change it. **Day out** plans the trip to a place and
  lists what's a short walk from the station for 2 hours, half a day or a full day
  (museums, beaches, cinemas, shopping centres, cafés, from OpenStreetMap), a stop
  further on for a full day, and the trains home.
- **Live, and honest about it.** Live delays come from Transport Victoria's feeds, and
  a trip that won't work today (a cancellation, a change you'd miss) is left out.
- **Works when the AI doesn't.** Groq answers first, Gemini if Groq is busy, and
  common questions are answered straight from the timetable if both are out.
- **Tested, not just demoed.** 63 questions, with the right answers worked out from
  the timetable: **63 of 63** with the AI, every number grounded, 10 of 10 prompt
  injections resisted ([results](evaluation/README.md)).

## See it in action

**Explore** shows every station you can reach in the time you have, coloured on the map
by how long it takes; tap one to plan the trip.

![Explore from Glenferrie at 8:00 am: 63 stations within 30 minutes, counting the wait for the train, with a slider to change the time and the closest stations listed; the map colours each reachable station in 15-minute bands, with Glenferrie marked You](docs/screenshots/web-explore.png)

**Day out** plans a day somewhere: the trip there, what's a walk from the station for 2
hours, half a day or a full day, and the trains home.

![Day out in Williamstown for a full day: the 10:17 am train there, arriving 10:57 am, then places a walk away, grouped by the water, things to see and museums, each with its walk time; the map shows them as numbered pins around Williamstown and Williamstown Beach stations](docs/screenshots/web-dayout.png)

To run it yourself, every command is in the [technical reference](docs/technical.md).

## How answers are checked

Compass helps people decide how to travel; it never books or changes anything.

- **Every number is checked** against the data before you see it.
- **Claims are checked too:** "stay on the same train" needs a train that really
  continues, a deadline answer must name the latest train that makes it, and alert
  text (written by others) can't be quoted or turn into links or phone numbers.
- **A reply that fails** gets one retry; if it fails again, Compass answers from the
  data itself.

## Limitations

- **Fares are estimates.** A full-fare myki 2-hour fare (or "up to" the daily cap for
  regional trips, and free inside the Free Tram Zone), from published fares kept by
  date in `compass/fares.py`. Dates with no published fares show no price, and
  concessions, Early Bird and the zone's exact edges aren't worked out.
- **No buses yet.** Trains and trams are covered; buses (tens of thousands of stops)
  would need a heavier trip search than a free server can run, so Compass says so
  instead of guessing.
- **Walking times are estimates** from straight-line distance, not a street map.
- **Tram live data refreshes every 60 seconds** and has no delay field, so tram delays
  are worked out from predicted times.
- **The odds need history.** The collector has run for days, not months, so most
  chances fall back to broader groups (the whole line, or the network at that time of
  day), and each answer says which group it used.
- **Free AI tiers are small.** Groq's free plan allows 100 requests a day per model, so
  the evaluation runs over two days and a busy demo falls back to Gemini, then to rules.
- **The evaluation is mine.** The 63 questions and their scoring were written for this
  project, and the three first-pass misses were re-run after fixing them; the results
  show the method works, not how it would do on everyone's questions.
- **Guards check numbers and two kinds of claim, not every word.** In one test the model
  picked the right train but left out its arrival time; that's scored as a failure.
- **Suburb distances are straight lines** from the ABS centre of each suburb, labelled as such.
- **Day out's places are OpenStreetMap's.** What's listed, and its opening hours, are only
  as complete and current as the map; hours are shown only when they're in a simple form,
  and the places file is refreshed by hand with the timetable.
- **Explore covers trains.** It colours train stations (not tram stops) and looks 90
  minutes ahead.
- **The timetable is a download.** It covers the next six weeks and should be rebuilt
  weekly, when PTV publishes a new download; live
  trains on newer versions are matched by line, pattern and train number (116 of 119 on
  a first live run).

## Contributing

Suggestions are welcome as issues or pull requests from a fork. Every change must pass
the automated tests and security scans and be approved by the maintainer before it is
merged. Please report security issues privately (see [SECURITY.md](SECURITY.md)).

Data: Transport Victoria timetable and live feeds, and ABS suburbs, both under CC BY 4.0.
Compass is a personal project, not affiliated with PTV, Metro Trains, V/Line or Yarra Trams.
