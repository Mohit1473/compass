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
from datetime import date, datetime, timedelta
from datetime import time as dtime

from ..config import TZ
from ..timetable import metres_between

SESSION_MINUTES = 30
MAX_SESSIONS = 300
PER_VISITOR = 12               # questions...
PER_VISITOR_WINDOW = 10 * 60   # ...per 10 minutes
AI_PER_MINUTE = 2              # questions the AI answers per minute, all visitors together
SUGGEST_PER_VISITOR = 400      # search-box lookups (one per pause in typing)...
SUGGEST_WINDOW = 10 * 60       # ...per 10 minutes
SUGGESTIONS = 6
MAP_PER_VISITOR = 40           # Explore and Day out searches...
MAP_WINDOW = 10 * 60           # ...per 10 minutes
MAP_DAYS = 7                   # how far ahead Explore and Day out look (today included)
FIRST_TRAIN_MINUTES = 180      # Explore says when the first train leaves, within 3 hours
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

    def __init__(self, tools, llm, colours=None, notes=(), clock=time.monotonic, key=None,
                 map_tools=None, places=None):
        from ..agent.core import Agent
        self.tools, self.llm, self.notes = tools, llm, list(notes)
        # Explore and Day out use their own timetable connection (map_tools), so they
        # never wait behind a question the AI is answering. places: pois.Places, or None.
        self.map_tools = map_tools or tools
        self.places_osm = places
        self.map_lock = threading.Lock() if map_tools is not None else None
        self.maps = Limiter(MAP_PER_VISITOR, MAP_WINDOW, clock=clock)
        self._network = None
        self.colours = colours or {}
        self.key = key or []
        self.sessions = Sessions(lambda: Agent(tools, llm, budget=AI_BUDGET), clock=clock)
        self.visitors = Limiter(PER_VISITOR, PER_VISITOR_WINDOW, clock=clock)
        self.ai = Limiter(AI_PER_MINUTE, 60, clock=clock)
        self.lookups = Limiter(SUGGEST_PER_VISITOR, SUGGEST_WINDOW, clock=clock)
        # One question at a time: the timetable's database connection is shared, and a
        # demo's traffic fits easily (Groq answers in a second or two).
        self.lock = threading.Lock()
        if self.map_lock is None:
            self.map_lock = self.lock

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

    # -- the map, Explore and Day out
    def network(self):
        """The network map: lines (with colours), stations and the stretches of line
        between them, as indexes into those lists. Worked out once, then kept."""
        if self._network is None:
            with self.map_lock:
                stations, segs = self.map_tools.tt.network()
                placed = [st for st in stations if st.lat is not None]
                segs = neighbours_only(segs, {st.station_id: (st.lat, st.lon) for st in placed})
                index = {st.station_id: i for i, st in enumerate(placed)}
                lines, line_index, out = [], {}, []
                for line, network, a, b in segs:
                    if a not in index or b not in index:
                        continue
                    if line not in line_index:
                        line_index[line] = len(lines)
                        lines.append({"line": line, "network": network,
                                      "colour": self.colours.get(line, "#8A9096")})
                    out.append([line_index[line], index[a], index[b]])
                self._network = {
                    "stations": [{"id": st.station_id,
                                  "name": re.sub(r" #[A-Za-z]?\d+[A-Za-z]?$", "", st.name),
                                  "lat": round(st.lat, 5), "lon": round(st.lon, 5),
                                  "mode": st.mode} for st in placed],
                    "lines": lines, "segments": out}
        return Reply(200, self._network)

    def _map_request(self, visitor, payload):
        """(tools, start datetime, error Reply or None) for an Explore or Day out request:
        payload {"time": "HH:MM" or "", "date": "YYYY-MM-DD" or ""}."""
        if not isinstance(payload, dict):
            return None, None, Reply(400, {"error": "Send JSON."})
        if not self.maps.allow(visitor):
            return None, None, Reply(429, {"error": "That's a lot of searches in a few "
                                                    "minutes. Try again shortly."})
        tools = self.map_tools
        now = tools.now()
        when_time, when_date = payload.get("time") or "", payload.get("date") or ""
        if not isinstance(when_time, str) or not isinstance(when_date, str):
            return None, None, Reply(400, {"error": "Choose a time and day."})
        try:
            day = date.fromisoformat(when_date) if when_date else now.date()
        except ValueError:
            return None, None, Reply(400, {"error": "Choose a day from the list."})
        if not 0 <= (day - now.date()).days < MAP_DAYS:
            return None, None, Reply(400, {"error": "Choose a day in the next week."})
        m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", when_time)
        if when_time and not m:
            return None, None, Reply(400, {"error": "Choose a time from the list."})
        if m:
            start = datetime.combine(day, dtime(int(m[1]), int(m[2])), tzinfo=TZ)
        else:
            start = now if day == now.date() else datetime.combine(day, dtime(9, 0), tzinfo=TZ)
        if start < now - timedelta(minutes=1):
            return None, None, Reply(400, {"error": "That time has passed: choose a later "
                                                    "one, or another day."})
        if not tools.tt.covers(day):
            return None, None, Reply(400, {"error": "That day is outside the timetable "
                                                    "Compass has."})
        return tools, start, None

    @staticmethod
    def _place_text(payload, key):
        """What a From or To box says: a place name, or the visitor's own location
        (sent with this request only, rounded, never kept or logged)."""
        text = payload.get(key)
        if not isinstance(text, str) or not text.strip() or len(text) > 60:
            return None
        if text.strip().lower() in ("your location", "my location"):
            where = visitor_location(payload.get("location"))
            if not isinstance(where, tuple):
                return None
            return f"@{where[0]},{where[1]}"
        return text.strip()

    @staticmethod
    def _arrive_at(tools, text, notes):
        """Where a day out arrives: the station or stop named, or for a suburb, the
        train station near its centre, else the tram stop there (St Kilda), else the
        nearest station (with a note saying so)."""
        matches = tools.tt.find_station(text)
        if (matches and matches[0][1] >= 0.86) or tools.suburbs is None:
            return tools._station(text, notes)
        found = tools.suburbs.find(text)
        if not found:
            return tools._station(text, notes)
        suburb, _, lat, lon = found[0]
        for mode in ("train", "tram"):
            near = min(((metres_between(lat, lon, s.lat, s.lon), s) for s in tools.tt.stations
                        if s.mode == mode and s.lat), key=lambda x: x[0], default=None)
            if near and near[0] <= SUBURB_STOP_METRES:
                if _plain(near[1].name).lower() != suburb.lower():
                    kind = "station" if mode == "train" else "tram stop"
                    notes.append(_sentence(f"For {suburb}, this goes to "
                                           f"{_plain(near[1].name)} {kind}, near "
                                           "its centre"))
                return near[1]
        return tools._station(text, notes)

    def _one_stop_on(self, tools, here, arrive, skip, minutes=15, most=2):
        """For a full day: stations a short train ride on from where you arrive with
        things to do a short walk away: [{name, minutes, places, top: [names]}]."""
        if here.mode != "train" or arrive is None:
            return []
        found = []
        for sid, reached in tools.tt.reach(here.station_id, arrive, minutes).items():
            s = tools.tt.station(sid)
            if s.mode != "train" or not s.lat or any(
                    metres_between(s.lat, s.lon, k.lat, k.lon) <= 1500 for k in skip):
                continue
            top, count = self.places_osm.highlights(s.lat, s.lon, 800)
            if count >= 2:
                found.append((count, round((reached - arrive).total_seconds() / 60), s, top))
        found.sort(key=lambda f: (-f[0], f[1]))
        picked = []
        for count, mins, s, top in found:
            if any(metres_between(s.lat, s.lon, p[2].lat, p[2].lon) <= 1500 for p in picked):
                continue
            picked.append((count, mins, s, top))
            if len(picked) == most:
                break
        return [{"name": s.name, "minutes": m, "places": c, "top": t} for c, m, s, t in picked]

    def _better_days_out(self, tools, origin, start, here, plan, go, most=3):
        """When there's little to see at `here`: other stations with more, reached from
        the start in about the same time (the trip there + 15 min, at least 60), one per
        area (stations within 1.5 km count as one place: the city is one, not five).
        [{name, minutes, places}], most places first."""
        try:
            o = tools._station(origin, [])
        except Exception:                          # an origin it can't use: no ideas
            return []
        if o.mode != "train":
            near = next((sid for sid, _ in tools.tt._end_walks(o.station_id)
                         if tools.tt.station_mode(sid) == "train"), None)
            o = tools.tt.station(near) if near else None
        if o is None:
            return []
        limit = max(60, int(str(go["duration"]).split()[0]) + 15)
        reached = tools.tt.reach(o.station_id, start, limit)
        found = []
        for sid, arrives in reached.items():
            s = tools.tt.station(sid)
            if s.station_id == here.station_id or not s.lat:
                continue
            n = self.places_osm.worth_seeing(s.lat, s.lon, plan["metres"])
            if n >= 5:
                found.append((n, round((arrives - start).total_seconds() / 60), s))
        found.sort(key=lambda f: (-f[0], f[1]))
        picked = []
        for n, minutes, s in found:
            if any(metres_between(s.lat, s.lon, p[2].lat, p[2].lon) <= 1500 for p in picked):
                continue
            picked.append((n, minutes, s))
            if len(picked) == most:
                break
        return [{"name": s.name, "minutes": m, "places": n} for n, m, s in picked]

    def explore(self, visitor, payload):
        """Every train station you can reach within 90 minutes, from a start and a time:
        {"from", "from_id", "leaves", "date", "minutes": {station id: minutes}, notes}."""
        from ..agent.tools import ToolError
        tools, start, error = self._map_request(visitor, payload)
        if error:
            return error
        origin = self._place_text(payload, "from")
        if origin is None:
            return Reply(400, {"error": "Fill in From: a station, stop or suburb, or tap "
                                        "\"Use my location\"."})
        notes = []
        with self.map_lock:
            try:
                o = tools._station(origin, notes)
            except ToolError as e:
                return Reply(400, {"error": _sentence(str(e))})
            walk = 0
            if o.mode != "train":
                station = next(((sid, secs) for sid, secs in tools.tt._end_walks(o.station_id)
                                if tools.tt.station_mode(sid) == "train"), None)
                if station is None:
                    return Reply(400, {"error": f"Explore starts from a train station, and "
                                                f"there isn't one a short walk from {o.name}. "
                                                "Try the nearest station."})
                walk = station[1]
                stop, o = o, tools.tt.station(station[0])
                notes.append(f"Starts with a {max(1, round(walk / 60))} min walk from "
                             f"{stop.name} to {o.name} station.")
            leaves = start + timedelta(seconds=walk)
            reached = tools.tt.reach(o.station_id, leaves, tools.tt.REACH_MAX_MINUTES)
            # For "no station within 30 minutes": when the first train leaves.
            first = tools.tt.departures(o.station_id, leaves, limit=1,
                                        window_minutes=FIRST_TRAIN_MINUTES)
        mins = {sid: round((t - start).total_seconds() / 60) for sid, t in reached.items()}
        named = sorted(({"id": sid, "name": tools.tt.station(sid).name, "minutes": m}
                        for sid, m in mins.items()), key=lambda x: (x["minutes"], x["name"]))
        return Reply(200, {"from": o.name, "from_id": o.station_id,
                           "leaves": _clock(start), "date": _day(start),
                           "minutes": mins, "stations": named,
                           "first_train": ({"departs": _clock(first[0].departs),
                                            "minutes": round((first[0].departs - start)
                                                             .total_seconds() / 60)}
                                           if first else None),
                           "notes": [_sentence(n) for n in notes],
                           "how": "Minutes from the time you leave to arriving, counting the "
                                  "wait for the first train and 2 minutes for each change "
                                  "(5 between Metro and V/Line), from the timetable."})

    def dayout(self, visitor, payload):
        """A day out at a place: the trip there, places a short walk away (from
        OpenStreetMap) and trains home."""
        from ..agent.tools import ToolError
        tools, start, error = self._map_request(visitor, payload)
        if error:
            return error
        origin, place = self._place_text(payload, "from"), self._place_text(payload, "to")
        if origin is None:
            return Reply(400, {"error": "Fill in From: a station, stop or suburb, or tap "
                                        "\"Use my location\"."})
        if place is None or place.startswith("@"):
            return Reply(400, {"error": "Fill in To: the place you'd like to spend the day."})
        if self.places_osm is None:
            return Reply(503, {"error": "Day out's list of places isn't installed yet "
                                        "(python -m compass.pois download)."})
        from ..pois import FEW, STAYS
        stay = payload.get("stay") or "half"
        if stay not in STAYS:
            return Reply(400, {"error": "Choose how long you're staying from the list."})
        plan = STAYS[stay]
        notes = []
        with self.map_lock:
            try:
                d = self._arrive_at(tools, place, notes)
                there = tools.plan_trip(origin, d.name, start.strftime("%H:%M"),
                                        start.date().isoformat())
            except ToolError as e:
                return Reply(400, {"error": _sentence(str(e))})
            go = _trip_line(there["options"][0]) if there.get("options") else None
            nearby = sorted(((metres_between(d.lat, d.lon, s.lat, s.lon), s)
                             for s in tools.tt.stations
                             if s.mode == "train" and s.station_id != d.station_id and s.lat),
                            key=lambda x: x[0])
            nearby = [s for m, s in nearby[:2] if m <= NEARBY_STATION_METRES]
            groups = self.places_osm.day_out(d.lat, d.lon, start.date(),
                                             [(s.name, s.lat, s.lon) for s in nearby], stay)
            further = self.places_osm.further(d.lat, d.lon, start.date(),
                                              {p["name"] for _, items in groups for p in items},
                                              stay)
            worth = self.places_osm.worth_seeing(d.lat, d.lon, plan["metres"])
            others = (self._better_days_out(tools, origin, start, d, plan, go)
                      if worth < FEW and go else [])
            home, arrive = None, None
            if go:
                arrive = datetime.combine(start.date(), dtime(*map(int, go["arrives"].split(":"))),
                                          tzinfo=TZ)
                if arrive < start:                 # gets there after midnight
                    arrive += timedelta(days=1)
                back = arrive + timedelta(hours=plan["hours"])
                next_day = " the next day" if back.date() > start.date() else ""
                try:
                    found = tools.plan_trip(d.name, origin, back.strftime("%H:%M"),
                                            back.date().isoformat())
                    home = {"after": _clock(back) + next_day,
                            "trips": [_trip_line(o) for o in found.get("options", [])[:3]]}
                except ToolError:
                    home = None
            hops = (self._one_stop_on(tools, d, arrive, [d] + nearby)
                    if go and stay == "full" else [])
        for n in there.get("station_notes") or []:
            if _sentence(n) not in notes:
                notes.append(_sentence(n))
        return Reply(200, {
            "from": there.get("from"), "to": _plain(d.name), "place": place,
            "date": _day(start),
            "stop": {"name": _plain(d.name), "lat": d.lat, "lon": d.lon, "mode": d.mode},
            "nearby": [{"name": s.name, "lat": s.lat, "lon": s.lon} for s in nearby],
            "go": go, "home": home, "notes": notes,
            "groups": [{"title": t, "items": items} for t, items in groups],
            "further": further, "stay": plan["words"], "few": worth < FEW,
            "walk_minutes": {"2h": 12, "half": 20, "full": 30}[stay],
            "elsewhere": others, "one_stop_on": hops,
            "credit": "© OpenStreetMap contributors",
            "how": ["Places and opening hours are OpenStreetMap's (© OpenStreetMap "
                    "contributors): check hours before you go, especially on public holidays.",
                    "Walk times are Compass's estimate: the straight line × 1.3, at "
                    "walking pace.",
                    "Further afield: sights up to 4 km away, a longer walk or a local bus "
                    "(Compass doesn't plan buses), with the straight-line distance."]})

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


def neighbours_only(segs, where, detour=1.25):
    """Drop the stretches an express or limited-stop train makes between stations that
    aren't next to each other (Box Hill to East Richmond): when the line also runs
    through the stations in between, at most `detour` times as far, the long stretch
    is a shortcut, not track. Longest first, so each check uses the track that's left."""
    by_line = {}
    for seg in segs:
        if seg[2] in where and seg[3] in where:
            by_line.setdefault(seg[0], []).append(seg)
    keep = []

    def far(a, b):
        return metres_between(*where[a], *where[b])

    for edges in by_line.values():
        graph = {}
        for _, _, a, b in edges:
            graph.setdefault(a, set()).add(b)
            graph.setdefault(b, set()).add(a)
        for seg in sorted(edges, key=lambda e: -far(e[2], e[3])):
            a, b = seg[2], seg[3]
            budget = far(a, b) * detour
            graph[a].discard(b)
            graph[b].discard(a)
            # Is there another way along the line, not much longer? (shortest first)
            best, todo, found = {a: 0.0}, [(0.0, a)], False
            while todo and not found:
                todo.sort()
                d, at = todo.pop(0)
                for nxt in graph[at]:
                    nd = d + far(at, nxt)
                    if nd > budget or nd >= best.get(nxt, budget + 1):
                        continue
                    if nxt == b:
                        found = True
                        break
                    best[nxt] = nd
                    todo.append((nd, nxt))
            if found:
                continue                      # a shortcut: leave it out
            graph[a].add(b)
            graph[b].add(a)
            keep.append(seg)
    return sorted(keep)


NEARBY_STATION_METRES = 1600     # Day out: other stations this close are mentioned
SUBURB_STOP_METRES = 800         # Day out to a suburb: a stop this near its centre


def _plain(name):
    """A stop's name without its stop number: 'Fitzroy St/Grey St #135' -> 'Fitzroy St/Grey St'."""
    return re.sub(r" #[A-Za-z]?\d+[A-Za-z]?$", "", name or "")


def _sentence(text):
    text = (text or "").strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith((".", "?", "!")) else ".")


def _clock(when):
    """'8:03 am'."""
    return when.strftime("%I:%M %p").lstrip("0").lower()


def _day(when):
    return f"{when.strftime('%A')} {when.day} {when.strftime('%B')}"


def _trip_line(option):
    """One trip in brief, from a plan_trip option."""
    legs = option.get("legs") or []
    changes = [leg["from"] for leg in legs[1:]]
    out = {"departs": option["departs"], "arrives": option["arrives"],
           "duration": option.get("duration"), "changes": option.get("changes", 0),
           "change_at": changes, "line": legs[0].get("line") if legs else None}
    if option.get("fare"):
        out["fare"] = option["fare"]
    for key in ("walk_first", "walk_last"):
        if option.get(key):
            out[key] = _sentence(option[key])
    return out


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
