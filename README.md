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

![Compass answering a Deer Park to Richmond question with a journey card: V/Line to Southern Cross, change, Frankston line to Richmond](docs/screenshots/web-journey.png)

## Why Victorian trains and trams

Train apps answer with the timetable. The questions commuters actually ask are
different: *can I still make it by 9?*, *where do I change?*, *is my line running
normally?* A general AI chatbot will answer those confidently, with times it made up.
Compass puts the language model on rails: it understands the question, and the data
answers it.

| You ask | Compass uses | You get |
|---|---|---|
| "I live in Deer Park. How do I get to Richmond by 9?" | ABS suburbs, the timetable | Your nearest station and the latest train that makes it |
| "Box Hill to Melbourne University at 8am" | The timetable and walking links | Train to Melbourne Central, a 3-minute walk, then a Swanston St tram |
| "Next trams from Melbourne University" | The timetable and live feed | Departures by route, with live delays |
| "Is the Frankston line running normally?" | The live feed and alerts | Trains running, delays and cancellations |
| "Glenferrie to Flinders Street by 9: will I make it?" | Compass's own delay history | The chance of arriving on time, and how many trips it's based on |

## How it works

1. **Ask in your own words.** A suburb ("I live in Point Cook"), a station, a deadline
   ("by 9"), a leaving time ("at 7:50am"), or a follow-up ("and the one after?").
2. **The model chooses tools.** It can only reach facts through five read-only tools:
   find a station, plan a trip, list departures, find the nearest stations to a
   suburb, and check a line's status.
3. **The tools answer from data.** The PTV timetable for Metro, V/Line and trams (about
   320 train stations and 990 tram stops, the next six weeks), about 1,800 short walking
   links between stops and stations, Transport Victoria's live GTFS Realtime feeds, a delay history Compass
   collects itself, and the ABS list of every Victorian suburb.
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
- **Live, and honest about it.** Live delays come from Transport Victoria's feeds, and
  a trip that won't work today (a cancellation, a change you'd miss) is left out.
- **Works when the AI doesn't.** Groq answers first, Gemini if Groq is busy, and
  common questions are answered straight from the timetable if both are out.
- **Tested, not just demoed.** 63 questions, with the right answers worked out from
  the timetable: **63 of 63** with the AI, every number grounded, 10 of 10 prompt
  injections resisted ([results](evaluation/README.md)).

## See it in action

<p align="center"><img src="docs/screenshots/web-tram.png" width="420" alt="A train and tram trip: Belgrave line to Melbourne Central, a 3-minute walk, then tram 5 to Melbourne University"></p>

| From your location | Tram departures |
|---|---|
| ![Use my location on a phone: from near Glenferrie to Flinders Street, starting at Glenferrie station with the walk](docs/screenshots/web-phone-location.png) | ![Next trams from Melbourne University on a phone](docs/screenshots/web-phone-departures.png) |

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
