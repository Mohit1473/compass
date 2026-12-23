"""Compass on the web: one chat page and a small JSON API, standard library only.

    python -m compass.web                 # http://127.0.0.1:8000
    python -m compass.web --host 0.0.0.0 --port 7860   # when hosting

POST /api/ask {"question": "...", "session": "...", "trip": {"from": "...", "to": "...",
"when": "by 09:00 tomorrow"}} (trip: what the From and To boxes say, if filled in) returns the answer text, who
answered it, and journey cards built from the tool results. GET /api/places?q=rich
suggests stations, tram stops and suburbs for the From and To boxes. GET /api/health
says what is switched on. Everything else is a fixed list of static files.

Each visitor gets their own conversation (an Agent with memory), kept for
SESSION_MINUTES. The timetable, live feeds and the AI client are shared.

Limits keep a public demo inside the free AI tiers: each visitor may ask
PER_VISITOR questions per PER_VISITOR_WINDOW, and the AI answers at most
AI_PER_MINUTE questions a minute overall. Past that, answers come from Compass's
own rule-based reader, straight from the timetable, and say so.

Nothing secret leaves the server: replies are the agent's checked text plus data
fields picked out here, never raw tool output or error details.
"""
import re
import secrets
import sys
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass

SESSION_MINUTES = 30
MAX_SESSIONS = 300
PER_VISITOR = 12               # questions...
PER_VISITOR_WINDOW = 10 * 60   # ...per 10 minutes
AI_PER_MINUTE = 2              # questions the AI answers per minute, all visitors together
SUGGEST_PER_VISITOR = 400      # search-box lookups (one per pause in typing)...
SUGGEST_WINDOW = 10 * 60       # ...per 10 minutes
SUGGESTIONS = 6
MAX_BODY = 4096                # bytes in a request
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class Limiter:
    """At most `limit` events per `window` seconds for each key (sliding window)."""

    def __init__(self, limit, window, clock=time.monotonic, max_keys=5000):
        self.limit, self.window, self.clock, self.max_keys = limit, window, clock, max_keys
        self._events = OrderedDict()

    def allow(self, key="all"):
        now = self.clock()
        events = self._events.pop(key, None) or deque()
        while events and events[0] <= now - self.window:
            events.popleft()
        allowed = len(events) < self.limit
        if allowed:
            events.append(now)
        self._events[key] = events                  # most recently used last
        while len(self._events) > self.max_keys:
            self._events.popitem(last=False)
        return allowed

    def wait(self, key="all"):
        """Seconds until `key` may go again (0 if it may now)."""
        events = self._events.get(key)
        if not events or len(events) < self.limit:
            return 0
        return max(0, int(events[0] + self.window - self.clock()) + 1)


class Sessions:
    """Visitor conversations: id -> Agent, dropped after SESSION_MINUTES unused."""

    def __init__(self, make_agent, clock=time.monotonic, minutes=SESSION_MINUTES,
                 limit=MAX_SESSIONS):
        self.make_agent, self.clock = make_agent, clock
        self.ttl, self.limit = minutes * 60, limit
        self._items = OrderedDict()

    def get(self, session_id):
        """(id, agent): the visitor's conversation, or a new one if the id is unknown,
        expired or malformed. Ids are made here, never taken from the visitor."""
        now = self.clock()
        for sid in [s for s, (_, used) in self._items.items() if now - used > self.ttl]:
            del self._items[sid]
        if isinstance(session_id, str) and SESSION_ID.match(session_id) \
                and session_id in self._items:
            agent, _ = self._items.pop(session_id)
        else:
            session_id, agent = secrets.token_urlsafe(18), self.make_agent()
        self._items[session_id] = (agent, now)
        while len(self._items) > self.limit:
            self._items.popitem(last=False)
        return session_id, agent

    def __len__(self):
        return len(self._items)


# -- what the page shows besides the text: journey and departure cards
TRIP_FIELDS = ("departs", "arrives", "duration", "changes", "spare_before_deadline",
               "meets_deadline", "chance_of_arriving_by_deadline", "history", "warning",
               "walk_first", "walk_last", "fare", "fare_note")
LEG_FIELDS = ("line", "mode", "towards", "from", "departs", "to", "arrives", "platform",
              "change_here", "stay_on", "live", "expected_arrival", "replacement_bus")
DEPARTURE_FIELDS = ("departs", "line", "towards", "platform", "live")


def _line_name(label):
    return (label or "").removesuffix(" (V/Line)")


def _is_tram(label):
    return (label or "").startswith("Route ")


def cards(answer, colours):
    """Journey and departure cards from an answer's tool results, newest last.
    Only listed fields, so nothing unexpected (or untrusted) reaches the page."""
    out = []
    for call in answer.tool_calls:
        result = call.get("result") or {}
        if not isinstance(result, dict) or "error" in result:
            continue
        if call.get("tool") == "plan_trip" and result.get("options"):
            # Trips that won't work with the live times (a missed change, a cancellation)
            # are left off the card, as long as one that works is there instead.
            shown = [o for o in result["options"] if not o.get("warning")] or result["options"]
            options = []
            for o in shown:
                option = {k: o[k] for k in TRIP_FIELDS if k in o}
                option["legs"] = []
                for leg in o.get("legs", []):
                    item = {k: leg[k] for k in LEG_FIELDS if k in leg}
                    item["colour"] = colours.get(_line_name(leg.get("line")), "")
                    item["vline"] = (leg.get("line") or "").endswith("(V/Line)")
                    option["legs"].append(item)
                options.append(option)
            out.append({"kind": "trip", "from": result.get("from"), "to": result.get("to"),
                        "date": result.get("date"), "arrive_by": result.get("arrive_by"),
                        "latest": result.get("latest_train_that_makes_it"),
                        "notes": [n for n in (result.get("station_notes") or [])
                                  + [result.get("note_time")] if n],
                        "status": result.get("live_note"),
                        "options": options})
        elif call.get("tool") == "next_departures" and result.get("departures"):
            deps = []
            for d in result["departures"]:
                item = {k: d[k] for k in DEPARTURE_FIELDS if k in d}
                if _is_tram(d.get("line")):
                    item["mode"] = "tram"
                item["colour"] = colours.get(_line_name(d.get("line")), "")
                deps.append(item)
            out.append({"kind": "departures", "station": result.get("station"),
                        "notes": list(result.get("station_notes") or []),
                        "status": result.get("live_note"),
                        "departures": deps})
    return out[-3:]


# Longest the AI may take over one answer on the site; after that the visitor gets the
# timetable's answer (or a short apology) rather than a page that seems stuck.
AI_BUDGET = 45

# Victoria, roughly: a shared location outside this box isn't used.
VICTORIA = (-39.3, -33.9, 140.9, 150.1)


def visitor_location(value):
    """A location sent with a question: (lat, lon) rounded to about 100 m, None for
    none (or anything malformed), or "outside" for a place outside Victoria. It is
    kept only in that visitor's conversation, and never logged."""
    if not isinstance(value, dict):
        return None
    lat, lon = value.get("lat"), value.get("lon")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lon)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    south, north, west, east = VICTORIA
    if not (south <= lat <= north and west <= lon <= east):
        return "outside"
    return round(lat, 3), round(lon, 3)


def short_text(found, answer):
    """When Compass answers without the AI, the cards carry the details: one or two
    plain sentences are enough above them. (Which of the three answered is still in the
    API's answered_by field and the evaluation records; the page doesn't show it.)"""
    lines = []
    for card in found:
        if card["kind"] == "trip":
            # Lead with a trip that works with the live times, if there is one.
            first = next((o for o in card["options"] if not o.get("warning")),
                         card["options"][0])
            lead = next((o for o in card["options"] if o["departs"] == card.get("latest")),
                        first)
            modes = {leg.get("mode", "train") for leg in lead["legs"]}
            word = {"tram"} == modes and "tram" or {"train"} == modes and "train" or "service"
            if card.get("arrive_by"):
                lines.append(f"The latest {word} from {card['from']} that gets to {card['to']} "
                             f"by {card['arrive_by']} leaves at {card['latest']}."
                             if card.get("latest") else
                             f"No train or tram from {card['from']} gets to {card['to']} by "
                             f"{card['arrive_by']}. Here are the nearest options.")
            else:
                lines.append(f"The next {word} from {card['from']} to {card['to']} leaves at "
                             f"{first['departs']} and arrives at {first['arrives']}.")
    return "\n".join(lines)          # departures: the card's heading says it all


def answered_by(answer, llm):
    if answer.mode == "ai":
        model = getattr(llm, "model", "") or ""
        provider = getattr(llm, "provider", "") or ""
        if provider == "chain":
            provider = llm.clients[llm.active].provider
        name = {"groq": "Groq", "gemini": "Gemini", "mistral": "Mistral"}.get(provider, "AI")
        return f"{name} ({model}), every number checked against the timetable" \
            if model else f"{name}, every number checked against the timetable"
    if answer.mode == "data":
        return "Compass, straight from the timetable data"
    return "Compass's simple reader, straight from the timetable (AI not available)"


@dataclass
class Reply:
    status: int
    body: dict


class App:
    """The web app without HTTP, so it can be tested directly."""

    def __init__(self, tools, llm, colours=None, notes=(), clock=time.monotonic, key=None):
        from ..agent.core import Agent
        self.tools, self.llm, self.notes = tools, llm, list(notes)
        self.colours = colours or {}
        self.key = key or []
        self.sessions = Sessions(lambda: Agent(tools, llm, budget=AI_BUDGET), clock=clock)
        self.visitors = Limiter(PER_VISITOR, PER_VISITOR_WINDOW, clock=clock)
        self.ai = Limiter(AI_PER_MINUTE, 60, clock=clock)
        self.lookups = Limiter(SUGGEST_PER_VISITOR, SUGGEST_WINDOW, clock=clock)
        # One question at a time: the timetable's database connection is shared, and a
        # demo's traffic fits easily (Groq answers in a second or two).
        self.lock = threading.Lock()

    def health(self):
        return Reply(200, {"ok": True, "ai": self.llm is not None,
                           "live": self.tools.live is not None,
                           "odds": self.tools.odds is not None,
                           "conversations": len(self.sessions)})

    def lines(self):
        """The colour key: which colour is which line, in words."""
        return Reply(200, {"groups": self.key})

    def places(self, visitor, text):
        """Suggestions for the From and To boxes: train stations, then suburbs, then
        tram stops, best match first. In memory only (no database, no AI), so it never
        waits for a question being answered."""
        if not isinstance(text, str) or len(text) > 60:
            return Reply(400, {"error": "Type a shorter place name."})
        if not self.lookups.allow(visitor):
            return Reply(429, {"error": "Too many lookups: try again in a few minutes."})
        found, seen = [], set()
        for station, rank in self.tools.tt.suggest(text, limit=SUGGESTIONS * 2):
            name = re.sub(r" #[A-Za-z]?\d+[A-Za-z]?$", "", station.name)
            tram = station.mode == "tram"
            found.append((rank, 2 if tram else 0, name, "Tram stop" if tram else "Station"))
        suburbs = self.tools.suburbs
        for name, _ in (suburbs.suggest(text, limit=3) if suburbs else []):
            found.append((3 if _starts(name, text) else 2, 1, name, "Suburb"))
        found.sort(key=lambda f: (-f[0], f[1], len(f[2]), f[2]))
        places = []
        for _, _, name, kind in found:
            # A suburb with a station of the same name is the station; a tram stop on
            # both sides of the road is one place.
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            places.append({"name": name, "kind": kind})
            if len(places) == SUGGESTIONS:
                break
        return Reply(200, {"places": places})

    def ask(self, visitor, payload):
        if not isinstance(payload, dict):
            return Reply(400, {"error": "Send JSON like {\"question\": \"...\"}."})
        question = payload.get("question")
        if not isinstance(question, str) or not question.strip():
            return Reply(400, {"error": "Type a question first."})
        if len(question) > 500:
            return Reply(400, {"error": "That's too long: keep questions under 500 "
                                        "characters."})
        if not self.visitors.allow(visitor):
            wait = self.visitors.wait(visitor)
            return Reply(429, {"error": f"That's a lot of questions in a few minutes. "
                                        f"Try again in about {max(1, wait // 60)} min."})
        location_note = None
        with self.lock:
            session_id, agent = self.sessions.get(payload.get("session"))
            if "location" in payload:
                where = visitor_location(payload["location"])
                if where == "outside":
                    location_note = ("Your location looks to be outside Victoria, so it isn't "
                                     "used.")
                    where = None
                agent.set_location(*(where or (None, None)))
            trip = payload.get("trip")
            agent.set_trip(*((trip.get("from"), trip.get("to"), trip.get("when"))
                             if isinstance(trip, dict) else (None, None)))
            if self.llm is not None and not self.ai.allow():
                answer = agent.offline(question, "the AI is busy with other people's questions",
                                       temporary=True)
            else:
                answer = agent.ask(question)
        if self.llm is not None and answer.mode != "ai" and answer.note:
            # Why the AI didn't answer, for the server log (Render's Logs tab): never the
            # question, the visitor or a key (provider errors blank keys out).
            sys.stderr.write(f"AI not used ({answer.mode}): {answer.note[:200]}\n")
        found = cards(answer, self.colours)
        text = answer.text
        if answer.mode != "ai" and found:
            text = short_text(found, answer)       # the cards already show the details
        body = {"session": session_id, "text": text, "mode": answer.mode,
                "answered_by": answered_by(answer, self.llm), "cards": found}
        if location_note:
            body["location_note"] = location_note
        return Reply(200, body)


def _starts(name, text):
    return name.lower().startswith(text.strip().lower())


# PTV's colour for trams on its maps and signs: every route the same green, so a trip
# reads as train, then tram, at a glance (each route's own colour is in the data too).
TRAM_GREEN = "#78BE20"


def line_colours(timetable):
    """{line name: '#RRGGBB'}: the timetable's route colours for trains, PTV's tram
    green for every tram route."""
    out = {}
    # Replacement buses share one colour (orange) across every line: never let it win.
    for row in timetable.db.execute("SELECT line, colour, network FROM routes "
                                    "ORDER BY replacement, network, line"):
        if row["network"] == "Tram":
            out.setdefault(row["line"], TRAM_GREEN)
            continue
        colour = (row["colour"] or "").strip().lstrip("#")
        if re.fullmatch(r"[0-9A-Fa-f]{6}", colour):
            out.setdefault(row["line"], "#" + colour.upper())
    return out


def colour_name(hex_colour):
    """'#152C6B' -> 'dark blue': a plain name for a line colour, so the key can say it
    in words (colour alone doesn't work for everyone)."""
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    hi, lo = max(r, g, b), min(r, g, b)
    light = (hi + lo) / 2
    if hi - lo < 0.12:
        return "grey" if 0.2 < light < 0.85 else ("black" if light <= 0.2 else "white")
    if hi == r:
        hue = (60 * ((g - b) / (hi - lo))) % 360
    elif hi == g:
        hue = 60 * ((b - r) / (hi - lo)) + 120
    else:
        hue = 60 * ((r - g) / (hi - lo)) + 240
    for limit, name in ((15, "red"), (40, "orange"), (70, "yellow"), (165, "green"),
                        (190, "teal"), (255, "blue"), (300, "purple"), (345, "pink"),
                        (360, "red")):
        if hue < limit:
            break
    if name in ("blue", "green"):
        return f"dark {name}" if light < 0.33 else f"light {name}" if light > 0.5 else name
    return name


def line_key(timetable):
    """What each line colour means, for the page's key: trains grouped by colour, then
    V/Line, then trams. From the timetable, so it matches what the cards show."""
    groups = {}
    for row in timetable.db.execute("SELECT DISTINCT line, colour, network FROM routes "
                                    "WHERE replacement = 0 AND network != 'Tram' "
                                    "ORDER BY line"):
        colour = (row["colour"] or "").strip().lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", colour):
            continue
        group = groups.setdefault((row["network"], colour),
                                  {"network": row["network"], "colour": "#" + colour,
                                   "name": colour_name(colour), "lines": []})
        group["lines"].append(row["line"])
    out = sorted(groups.values(), key=lambda g: (g["network"] != "Metro", -len(g["lines"]),
                                                  g["lines"][0]))
    if timetable.db.execute("SELECT 1 FROM routes WHERE network = 'Tram' LIMIT 1").fetchone():
        out.append({"network": "Tram", "colour": TRAM_GREEN, "name": colour_name(TRAM_GREEN),
                    "lines": ["every tram route"]})
    return out
