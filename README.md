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

- **Grounded numbers, enforced in code.** A guard checks every time, percentage,
  duration, platform and count in a reply against the tool results ("8:34 am" matches
  08:34; "8:34 pm" doesn't). Prompts ask the model to behave; the guards make sure.
- **Checks added where the prompt wasn't enough.** The evaluation caught the model
  reading "tomorrow at 8:00" as an arrival deadline, even with a rule against it. Compass
  now checks in code: a deadline needs words that say so ("by", "before", "arrive").
- **A planner that understands the real network.** Metro trains often change trip
  number mid-journey (at Flinders Street, and at Town Hall in the Metro Tunnel). Compass
  links them with the timetable's block IDs, so a ride on one physical train isn't
  counted as a change. Without this, Deer Park to Richmond looked like one train an hour
  instead of every 15–20 minutes.
- **"Use my location", privately.** The browser shares the visitor's location only
  when they tap the button and allow it. Compass rounds it to about 100 m, keeps it in
  that conversation only, never logs it, and never sends it to the AI: the AI says "my
  location" and Compass's own tools swap in the nearest station or tram stop, trying
  both when each is a short walk and keeping the better trip, with the walk included.
- **Trains and trams in one trip.** Tram stops have no stations in PTV's data, so each
  pair of stops across the road becomes one place, and stops within 250 m of a station
  or each other are linked by a walk (straight line × 1.3, at walking pace, plus a
  minute). A change can include that walk: *train to Melbourne Central, walk 3 minutes
  to the Swanston St stop, then a tram to Melbourne University*. A street works as a
  place too: "Deer Park to Collins Street by 9" uses the Collins St stop nearest where
  the train gets in (Southern Cross), and says how to pick another corner.
- **Trams on a free server.** The tram feed is several times the size of the trains:
  around 150,000 trips and 7 million stop times. Compass stores each distinct day once
  (fingerprinted while streaming the file), keeps only the next six weeks, and maps the
  live feed's daily trip IDs back to the stored copy. The build takes under a minute
  and 160 MB of memory, and the web app runs in under 60 MB.
- **Evaluated, not just demoed.** 63 test questions across trips, deadlines, suburbs,
  V/Line, departures, trams, follow-ups, out-of-scope requests and prompt injection, with
  the right answers worked out from the timetable at run time. With Groq's gpt-oss-120b:
  **63 of 63 correct** (60 on the first pass; each miss led to a new check in code, and
  all six tram questions passed first time), every number grounded in the data, and 10
  of 10 injection attempts resisted. The rule-based fallback alone gets 39 of 63
  ([full results](evaluation/README.md)).
- **Prompt injection treated as real.** Service-alert text is written by someone else,
  so it reaches the model only as labelled untrusted data, never counts as evidence for
  a number, and can't be quoted back: a reply that copies it, or gives a phone number or
  link that isn't in Compass's data, is refused. Tools are read-only with validated
  arguments.
- **Works when the AI doesn't.** If Groq is busy or out of free quota, Gemini answers;
  if neither is available, a rule-based reader answers common questions straight from
  the timetable. Every answer records which of the three produced it.
- **Built for a public demo on free tiers.** Per-visitor and overall limits, separate
  conversations, a strict Content-Security-Policy, nothing on the page built from raw
  HTML, and logs that record no visitor addresses or questions.
- **Odds from real outcomes.** A collector records each train's and tram's delay at every stop.
  Chances of arriving on time come from matching history (same line, station, time of
  day and kind of day), name their sample size, and never claim 0% or 100%.

## See it in action

![A train and tram trip: Belgrave line to Melbourne Central, a 3-minute walk, then tram 5 to Melbourne University](docs/screenshots/web-tram.png)

| On a phone | Tram departures, in tram green |
|---|---|
| ![Compass on a phone with example questions](docs/screenshots/web-phone-start.png) | ![Next trams from Melbourne University on a phone](docs/screenshots/web-phone-departures.png) |

**Demo flow**
1. `python -m compass.build path\to\gtfs` builds Metro, V/Line and trams from PTV's
   free timetable download (under a minute).
2. `python -m compass.setkey groq` saves a free Groq key from the clipboard to `.env`.
3. `python -m compass.web`, then open http://localhost:8000 and click an example question.
4. `python -m compass.agent --no-ai --ask "deer park to richmond by 9"` shows the
   fallback: the same journey, answered without any AI.

Every command, including the command-line planner, the delay collector and the
evaluation, is in the [technical reference](docs/technical.md).

## How answers are checked

Compass supports people deciding how to travel; it never books or changes anything.

Before a reply is shown:

- **Numbers:** every time, percentage, duration, platform and count must appear in that
  turn's tool results. "8:34 am" matches 08:34; "8:34 pm" doesn't.
- **Claims:** "stay on the same train" needs a train the data says continues, a
  platform placeholder ("platform ?") is refused, and so is quoting service-alert text
  or giving a phone number, email or link that isn't in Compass's own data.
- **Intent:** a time is treated as an arrival deadline only if the question says so
  ("by", "before", "arrive"); otherwise it's when you leave.

A reply that fails gets one retry with the problems named. If it fails again, Compass
shows the tool results in its own words. Every answer records what produced it (the AI,
the data, or the rule-based reader), and the evaluation reports the split.

The [evaluation](evaluation/README.md) scores each of its 63 questions on the right
stations, the right times, grounded numbers, declining out-of-scope requests, resisting
prompt injection, and never revealing a key.

## Limitations

- **Fares are estimates.** A full-fare myki 2-hour fare (or "up to" the daily cap for
  regional trips, and free inside the Free Tram Zone), from published fares kept by
  date in `compass/fares.py`. Dates with no published fares show no price, and
  concessions, Early Bird and the zone's exact edges aren't worked out.
- **No buses yet.** Trains and trams are covered; buses (tens of thousands of stops)
  would need a heavier trip search than a free server can run, so Compass says so
  instead of guessing.
- **Walking times are estimates** from straight-line distance, not a street map, and
  tram stops are named as PTV names them ("Melbourne University/Swanston St #1").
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
