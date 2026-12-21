"""Melbourne's train timetable (Metro and V/Line), from the public GTFS download.

`build()` turns one or more GTFS zips (Metro is folder 2, V/Line folder 1) into a small SQLite database (data/timetable.db) holding
only what Compass needs: stations, platforms, lines, trips, stop times and the service
calendar. `Timetable` answers questions against it: which station did the user mean,
and which trains run from A to B after a given time.

GTFS details handled here:
* A station ("Flinders Street Railway Station") has many stops, one per platform.
  Compass works with stations; platforms are kept for display.
* Times can pass 24:00 ("28:37:00" is 4:37 am the next day) for trips that start
  before midnight, so a query for 1 am also checks the previous day's services.
* A trip's times count from "noon minus 12 hours" on its service day, which matters
  on daylight-saving change days.
* Which services run on a date comes from calendar.txt, adjusted by the additions and
  removals in calendar_dates.txt (public holidays, works).
* Metro and V/Line share station IDs (vic:rail:SSS is Southern Cross in both), so a
  change between networks is just a change at a station. Their service IDs clash, so
  when several feeds are built together each feed's are prefixed ("01:T2_1").
"""
import csv
import difflib
import io
import re
import sqlite3
import zipfile
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .config import TZ

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE stations (station_id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL, lon REAL);
CREATE TABLE stops (stop_id TEXT PRIMARY KEY, station_id TEXT, name TEXT, platform TEXT);
CREATE TABLE routes (route_id TEXT PRIMARY KEY, line TEXT NOT NULL, long_name TEXT,
                     replacement INTEGER NOT NULL, colour TEXT, network TEXT NOT NULL);
CREATE TABLE trips (trip_id TEXT PRIMARY KEY, route_id TEXT NOT NULL, service_id TEXT NOT NULL,
                    headsign TEXT, direction INTEGER, block_id TEXT);
CREATE TABLE stop_times (trip_id TEXT NOT NULL, seq INTEGER NOT NULL, stop_id TEXT NOT NULL,
                         station_id TEXT, arr INTEGER NOT NULL, dep INTEGER NOT NULL);
CREATE TABLE services (service_id TEXT PRIMARY KEY, days TEXT NOT NULL, start TEXT, end TEXT);
CREATE TABLE service_dates (service_id TEXT NOT NULL, date TEXT NOT NULL, kind INTEGER NOT NULL);
CREATE TABLE hubs (station_id TEXT PRIMARY KEY, lines INTEGER NOT NULL);
"""
INDEXES = """
CREATE INDEX st_station_dep ON stop_times (station_id, dep);
CREATE INDEX st_trip_seq ON stop_times (trip_id, seq);
CREATE INDEX sd_date ON service_dates (date);
CREATE INDEX trips_block ON trips (block_id);
"""
# A station served by at least this many lines counts as an interchange.
HUB_MIN_LINES = 4

# Feed number in PTV route IDs ("aus:vic:vic-01-ART:") -> network name.
NETWORKS = {"01": "V/Line", "02": "Metro"}

WANTED = ("routes.txt", "stops.txt", "trips.txt", "stop_times.txt", "calendar.txt",
          "calendar_dates.txt")

# Everyday names people use that differ from the official station names.
ALIASES = {
    "the city": "Flinders Street", "city": "Flinders Street", "flinders": "Flinders Street",
    "spencer street": "Southern Cross", "southern x": "Southern Cross",
    "melb central": "Melbourne Central", "mc": "Melbourne Central",
    "jolimont mcg": "Jolimont", "mcg": "Jolimont",
}


def seconds(hhmmss):
    h, m, s = (int(x) for x in hhmmss.strip().split(":"))
    return h * 3600 + m * 60 + s


def short_name(name):
    """'Flinders Street Railway Station' -> 'Flinders Street';
    'St Albans Railway Station (St Albans)' -> 'St Albans'."""
    name = re.sub(r"\s*\([^)]*\)$", "", name.strip())
    return re.sub(r"\s+(Railway\s+)?Station$", "", name)


def feed_code(route_ids):
    """'01' for V/Line, '02' for Metro, from the route IDs; '' if they don't say."""
    for rid in route_ids:
        m = re.search(r"vic-(\d\d)-", rid)
        if m:
            return m[1]
    return ""


# ---- building ------------------------------------------------------------------
def build(zip_paths, db_path):
    """Build the timetable database from one GTFS zip or a list of them (Metro and
    V/Line together). Returns a summary dict."""
    if isinstance(zip_paths, (str, Path)):
        zip_paths = [zip_paths]
    zip_paths, db_path = [Path(z) for z in zip_paths], Path(db_path)
    tmp = db_path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    many = len(zip_paths) > 1
    try:
        with closing(sqlite3.connect(tmp)) as db:
            db.executescript(SCHEMA)
            stations, used, starts, ends, networks = {}, set(), [], [], []
            for index, zip_path in enumerate(zip_paths):
                with zipfile.ZipFile(zip_path) as z:
                    missing = [n for n in WANTED if n not in z.namelist()]
                    if missing:
                        raise ValueError(f"{zip_path.name} is not a GTFS zip, missing: "
                                         f"{', '.join(missing)}")
                    network = _load_feed(z, db, index, many, stations, used, starts, ends)
                    networks.append(network)
            db.executemany("INSERT INTO stations VALUES (?,?,?,?)",
                           [v for k, v in stations.items() if k in used])
            db.executescript(INDEXES)
            # Interchanges: stations served by several lines. Two-change trips only
            # change at these, which keeps the search fast and the advice sensible.
            db.execute(
                "INSERT INTO hubs SELECT st.station_id, COUNT(DISTINCT r.line) FROM stop_times st"
                " JOIN trips t USING (trip_id) JOIN routes r USING (route_id)"
                " WHERE r.replacement = 0 AND st.station_id IS NOT NULL"
                " GROUP BY st.station_id HAVING COUNT(DISTINCT r.line) >= ?", (HUB_MIN_LINES,))
            summary = {
                "source": ", ".join(z.parent.name + "/" + z.name for z in zip_paths),
                "networks": ", ".join(networks),
                "built_at": datetime.now(TZ).isoformat(timespec="seconds"),
                "valid_from": max(starts) if starts else "",   # dates every feed covers
                "valid_to": min(ends) if ends else "",
                "stations": len([k for k in stations if k in used]),
                "trips": db.execute("SELECT COUNT(*) FROM trips").fetchone()[0],
                "stop_times": db.execute("SELECT COUNT(*) FROM stop_times").fetchone()[0],
            }
            db.executemany("INSERT INTO meta VALUES (?,?)",
                           [(k, str(v)) for k, v in summary.items()])
            db.commit()
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(db_path)
    return summary


def _load_feed(z, db, index, many, stations, used, starts, ends):
    """Load one GTFS zip into the open database. Returns its network name."""
    def rows(name):
        with z.open(name) as f:
            yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))

    routes = list(rows("routes.txt"))
    code = feed_code(r["route_id"] for r in routes)
    network = NETWORKS.get(code, "Metro" if index == 0 else f"Network {index + 1}")
    prefix = f"{code or index + 1}:" if many else ""

    stop_station = {}
    for r in rows("stops.txt"):
        if r.get("location_type") == "1":
            stations.setdefault(r["stop_id"], (r["stop_id"], short_name(r["stop_name"]),
                                               float(r["stop_lat"]), float(r["stop_lon"])))
    stops = []
    for r in rows("stops.txt"):
        if r.get("location_type", "") in ("", "0"):
            parent = r.get("parent_station") or None
            stop_station[r["stop_id"]] = parent
            stops.append((r["stop_id"], parent, r["stop_name"], r.get("platform_code") or None))
    # Platforms both networks use appear in both feeds: keep the first copy.
    db.executemany("INSERT OR IGNORE INTO stops VALUES (?,?,?,?)", stops)
    db.executemany("INSERT INTO routes VALUES (?,?,?,?,?,?)", [
        (r["route_id"], r["route_short_name"] if "-R:" not in r["route_id"]
         else r["route_long_name"].replace(" Line", ""), r["route_long_name"],
         1 if "-R:" in r["route_id"] or "Replacement" in r["route_short_name"] else 0,
         r.get("route_color"), network) for r in routes])
    # block_id names the physical train; feeds are prefixed so blocks never collide.
    db.executemany("INSERT INTO trips VALUES (?,?,?,?,?,?)", [
        (r["trip_id"], r["route_id"], prefix + r["service_id"], r.get("trip_headsign"),
         int(r["direction_id"]) if r.get("direction_id") else None,
         (prefix + r["block_id"]) if r.get("block_id") else None)
        for r in rows("trips.txt")])
    batch = []
    for r in rows("stop_times.txt"):
        station = stop_station.get(r["stop_id"])
        used.add(station)
        batch.append((r["trip_id"], int(r["stop_sequence"]), r["stop_id"], station,
                      seconds(r["arrival_time"]), seconds(r["departure_time"])))
        if len(batch) >= 50_000:
            db.executemany("INSERT INTO stop_times VALUES (?,?,?,?,?,?)", batch)
            batch.clear()
    db.executemany("INSERT INTO stop_times VALUES (?,?,?,?,?,?)", batch)
    day_cols = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    cal = list(rows("calendar.txt"))
    db.executemany("INSERT INTO services VALUES (?,?,?,?)", [
        (prefix + r["service_id"], "".join(r[d] for d in day_cols), r["start_date"],
         r["end_date"]) for r in cal])
    db.executemany("INSERT INTO service_dates VALUES (?,?,?)", [
        (prefix + r["service_id"], r["date"], int(r["exception_type"]))
        for r in rows("calendar_dates.txt")])
    if cal:
        starts.append(min(r["start_date"] for r in cal))
        ends.append(max(r["end_date"] for r in cal))
    return network


# ---- querying ------------------------------------------------------------------
@dataclass(frozen=True)
class Station:
    station_id: str
    name: str
    lat: float
    lon: float


@dataclass(frozen=True)
class Leg:
    trip_id: str
    line: str
    headsign: str
    replacement_bus: bool
    from_station: str
    to_station: str
    departs: datetime
    arrives: datetime
    platform: str
    service_date: date
    first_stop: bool = False         # the trip starts here
    last_stop: bool = False          # the trip ends here
    from_station_id: str = ""
    to_station_id: str = ""
    from_seq: int = 0                # stop sequence at each end, for live delays
    to_seq: int = 0
    network: str = "Metro"           # "Metro" or "V/Line"
    block_id: str | None = None      # the physical train, when the timetable says


@dataclass(frozen=True)
class Journey:
    legs: tuple

    @property
    def departs(self):
        return self.legs[0].departs

    @property
    def arrives(self):
        return self.legs[-1].arrives

    @property
    def minutes(self):
        return round((self.arrives - self.departs).total_seconds() / 60)

    @property
    def changes(self):
        """Real changes: staying on a train that carries on under a new number isn't one."""
        return sum(1 for same in self.stays_on if not same)

    @property
    def stays_on(self):
        """True when a 'change' is the same train continuing under a new trip number,
        as Metro Tunnel trains do at Town Hall in the timetable data.

        Proof is the timetable's block_id (the physical train): both trips must share
        it. Only when neither trip has one does a Metro end-to-start within 3 minutes
        count. V/Line publishes no blocks, so a V/Line 'change' is always a change."""
        out = []
        for a, b in zip(self.legs, self.legs[1:]):
            joined = a.last_stop and b.first_stop and (b.departs - a.arrives) <= timedelta(minutes=3)
            if a.block_id or b.block_id:
                out.append(joined and a.block_id == b.block_id)
            else:
                out.append(joined and a.network == b.network == "Metro")
        return out

    # Single-leg conveniences
    @property
    def trip_id(self):
        return self.legs[0].trip_id

    @property
    def line(self):
        return self.legs[0].line

    @property
    def headsign(self):
        return self.legs[0].headsign

    @property
    def platform(self):
        return self.legs[0].platform

    @property
    def replacement_bus(self):
        return any(leg.replacement_bus for leg in self.legs)

    @property
    def service_date(self):
        return self.legs[0].service_date


def _normalise(text):
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(r"\b(railway station|train station|station|stn)\b", " ", text)
    text = re.sub(r"\bst\b", "street", text)
    text = re.sub(r"\bnth\b", "north", text)
    return re.sub(r"\s+", " ", text).strip()


def service_day_start(service_date):
    """When a GTFS service day starts counting: noon minus 12 hours, local time.
    Usually midnight, but correct on daylight-saving change days too."""
    noon = datetime(service_date.year, service_date.month, service_date.day, 12, tzinfo=TZ)
    return noon.astimezone(timezone.utc) - timedelta(hours=12)


class Timetable:
    def __init__(self, db_path):
        self.path = Path(db_path)
        if not self.path.exists():
            raise FileNotFoundError(
                f"No timetable at {self.path}. Build it first: python -m compass.build <zip>")
        self.db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True,
                                  check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.meta = dict(self.db.execute("SELECT key, value FROM meta").fetchall())
        self._stations = [Station(r["station_id"], r["name"], r["lat"], r["lon"])
                          for r in self.db.execute("SELECT * FROM stations ORDER BY name")]
        self._by_norm = {_normalise(s.name): s for s in self._stations}

    # -- stations
    @property
    def stations(self):
        return list(self._stations)

    def station(self, station_id):
        return next((s for s in self._stations if s.station_id == station_id), None)

    # Below this a match is a guess ("airport" -> "Aircraft"), so it isn't offered.
    MIN_MATCH = 0.65

    def find_station(self, text, limit=5):
        """Best matches for what someone typed, best first, as (station, score 0-1).
        Handles 'Flinders St', 'flinders street station', common nicknames and typos."""
        query = _normalise(text)
        if not query:
            return []
        query = _normalise(ALIASES.get(query, query))
        scored = []
        for norm, station in self._by_norm.items():
            if norm == query:
                score = 1.0
            elif norm.startswith(query) or query.startswith(norm):
                score = 0.9 - 0.01 * abs(len(norm) - len(query))
            elif query in norm:
                score = 0.8
            else:
                score = difflib.SequenceMatcher(None, query, norm).ratio() * 0.85
            scored.append((score, station))
        scored.sort(key=lambda x: (-x[0], x[1].name))
        return [(s, round(score, 3)) for score, s in scored[:limit] if score >= self.MIN_MATCH]

    def stop_ids(self, station_id):
        """Platform stop IDs of a station (live updates may name any of them)."""
        cache = self.__dict__.setdefault("_stop_cache", {})
        if station_id not in cache:
            cache[station_id] = {r[0] for r in self.db.execute(
                "SELECT stop_id FROM stops WHERE station_id=?", (station_id,))}
        return cache[station_id]

    def has_trip(self, trip_id):
        return self.db.execute("SELECT 1 FROM trips WHERE trip_id=?", (trip_id,)).fetchone() \
            is not None

    # -- matching live trips whose IDs carry a different timetable version
    TRIP_ID = re.compile(r"^(\d+)-([A-Z]+)--(\d+)-([^-]+)-(\w+)$")
    # Trains added on the day (not in the published timetable) arrive with IDs like
    # 'vic:02SUY:_:H:vpt._Sunbury_Z557_20261220': network 02, line SUY, train Z557.
    ADDED_TRIP_ID = re.compile(r"^vic:(\d\d)([A-Z]+):.*_([A-Za-z0-9]+)_(\d{8})$")

    @classmethod
    def trip_key(cls, trip_id):
        """('02','FKN','T3','4960') for '02-FKN--80-T3-4960': the ID minus its version."""
        m = cls.TRIP_ID.match(trip_id or "")
        return (m[1], m[2], m[4], m[5]) if m else None

    def _by_key(self):
        if getattr(self, "_key_index", None) is None:
            index = {}
            for (trip_id,) in self.db.execute("SELECT trip_id FROM trips"):
                key = self.trip_key(trip_id)
                if key:
                    index.setdefault(key, []).append(trip_id)
            self._key_index = index
        return self._key_index

    def scheduled_at(self, trip_id, stop_id, service_date):
        """Timetabled departure (or arrival) of a trip at a stop or station, or None."""
        row = self.db.execute(
            "SELECT arr, dep FROM stop_times WHERE trip_id=? AND (stop_id=? OR station_id=?)"
            " ORDER BY seq LIMIT 1", (trip_id, stop_id, stop_id)).fetchone()
        if row is None:
            return None
        return service_day_start(service_date) + timedelta(seconds=row["dep"] if row["dep"]
                                                           is not None else row["arr"])

    def match_live_trip(self, trip_id, service_date, checks=(), tolerance=120):
        """Find the timetable trip for a live trip ID.

        Returns (timetable_trip_id, how) where how is "exact", "number" (same line,
        pattern and train number in another timetable version, confirmed by times)
        or (None, reason). checks is a list of (stop_id, scheduled_datetime) pairs
        from the live feed (predicted time minus delay); every one must agree with
        the timetable within tolerance seconds.
        """
        if self.has_trip(trip_id):
            return trip_id, "exact"
        key = self.trip_key(trip_id)
        if key is None:
            if self.ADDED_TRIP_ID.match(trip_id or ""):
                return None, "extra train not in the timetable"
            return None, "unrecognised id"
        running = self.services_on(service_date)
        candidates = [t for t in self._by_key().get(key, [])
                      if self.db.execute("SELECT service_id FROM trips WHERE trip_id=?",
                                         (t,)).fetchone()[0] in running]
        if not candidates:
            return None, "no train with that number runs that day"
        if checks:
            agreeing = []
            for t in candidates:
                ok = True
                for stop_id, scheduled in checks:
                    timetabled = self.scheduled_at(t, stop_id, service_date)
                    if timetabled is None or abs((timetabled - scheduled).total_seconds()) > tolerance:
                        ok = False
                        break
                if ok:
                    agreeing.append(t)
            candidates = agreeing
            if not candidates:
                return None, "times don't agree with the timetable"
        if len(candidates) == 1:
            return candidates[0], "number"
        return None, "more than one possible train"

    def lines_at(self, station_id):
        return [r[0] for r in self.db.execute(
            "SELECT DISTINCT r.line FROM stop_times st JOIN trips t USING (trip_id)"
            " JOIN routes r USING (route_id) WHERE st.station_id=? AND r.replacement=0"
            " ORDER BY r.line", (station_id,))]

    # -- calendar
    def services_on(self, day):
        """Service IDs running on a date."""
        ymd = day.strftime("%Y%m%d")
        weekday = day.weekday()
        running = {r["service_id"] for r in self.db.execute(
            "SELECT service_id, days FROM services WHERE start<=? AND end>=?", (ymd, ymd))
            if r["days"][weekday] == "1"}
        for r in self.db.execute("SELECT service_id, kind FROM service_dates WHERE date=?",
                                 (ymd,)):
            if r["kind"] == 1:
                running.add(r["service_id"])
            elif r["kind"] == 2:
                running.discard(r["service_id"])
        return running

    def covers(self, day):
        ymd = day.strftime("%Y%m%d")
        return self.meta.get("valid_from", "") <= ymd <= self.meta.get("valid_to", "")

    # -- journeys
    MIN_CHANGE = timedelta(minutes=2)
    # Changing between Metro and V/Line usually means a different part of the station
    # (and at Southern Cross, a long walk), so allow more time.
    MIN_CROSS_NETWORK_CHANGE = timedelta(minutes=5)
    TWO_CHANGE_WHEN_NOTHING_WITHIN = timedelta(minutes=30)

    def _legs(self, origin_id, destination_id, after, window_minutes, limit,
              include_replacement=True):
        """Direct legs from origin to destination leaving in the window, soonest first."""
        found = {}
        local = after.astimezone(TZ)
        for service_date in (local.date() - timedelta(days=1), local.date()):
            services = self.services_on(service_date)
            if not services:
                continue
            start = service_day_start(service_date)
            lo = int((after.astimezone(timezone.utc) - start).total_seconds())
            hi = lo + window_minutes * 60
            if hi < 0:
                continue
            marks = ",".join("?" * len(services))
            sql = (
                "SELECT o.trip_id, o.dep, MIN(d.arr) AS arr, o.seq AS o_seq, MIN(d.seq) AS d_seq,"
                " t.headsign, t.block_id, r.line, r.replacement, r.network,"
                " s.platform, o.seq = (SELECT MIN(seq) FROM stop_times f"
                "   WHERE f.trip_id = o.trip_id) AS first_stop,"
                " MAX(d.seq) = (SELECT MAX(seq) FROM stop_times l"
                "   WHERE l.trip_id = o.trip_id) AS last_stop"
                " FROM stop_times o"
                " JOIN stop_times d ON d.trip_id = o.trip_id AND d.seq > o.seq"
                " JOIN trips t ON t.trip_id = o.trip_id"
                " JOIN routes r ON r.route_id = t.route_id"
                " LEFT JOIN stops s ON s.stop_id = o.stop_id"
                " WHERE o.station_id = ? AND d.station_id = ? AND o.dep BETWEEN ? AND ?"
                f" AND t.service_id IN ({marks})"  # nosec B608  # reviewed
                + ("" if include_replacement else " AND r.replacement = 0") +
                " GROUP BY o.trip_id, o.dep ORDER BY o.dep LIMIT ?")
            o_name = self.station(origin_id).name if self.station(origin_id) else origin_id
            d_name = (self.station(destination_id).name if self.station(destination_id)
                      else destination_id)
            for r in self.db.execute(sql, (origin_id, destination_id, max(lo, 0), hi,
                                           *services, limit)):
                departs = (start + timedelta(seconds=r["dep"])).astimezone(TZ)
                arrives = (start + timedelta(seconds=r["arr"])).astimezone(TZ)
                found[(r["trip_id"], departs)] = Leg(
                    r["trip_id"], r["line"], r["headsign"] or "", bool(r["replacement"]),
                    o_name, d_name, departs, arrives, r["platform"] or "", service_date,
                    bool(r["first_stop"]), bool(r["last_stop"]), origin_id, destination_id,
                    r["o_seq"], r["d_seq"], r["network"], r["block_id"])
        return sorted(found.values(), key=lambda leg: (leg.departs, leg.arrives))[:limit]

    def _feeders(self, destination_id):
        """Stations from which some train reaches the destination (cached)."""
        cache = self.__dict__.setdefault("_feeder_cache", {})
        if destination_id not in cache:
            cache[destination_id] = {r[0] for r in self.db.execute(
                "SELECT DISTINCT o.station_id FROM stop_times d"
                " JOIN stop_times o ON o.trip_id = d.trip_id AND o.seq < d.seq"
                " WHERE d.station_id = ? AND o.station_id IS NOT NULL", (destination_id,))}
        return cache[destination_id]

    # A train carrying on under a new number leaves within this many seconds of arriving
    # (the same limit Journey.stays_on uses).
    STAY_ON_SECONDS = 180

    def _through(self, origin_id, destination_id, after, window_minutes, limit,
                 include_replacement=True):
        """Rides on one physical train that changes trip number on the way: the trip from
        the origin ends at a station and the same train (same block) carries on from there
        to the destination. In Metro's timetable, trains from Southern Cross end at Flinders
        Street and continue to Richmond this way. Returns (leg, leg) pairs, soonest first."""
        pairs = []
        local = after.astimezone(TZ)
        for service_date in (local.date() - timedelta(days=1), local.date()):
            services = self.services_on(service_date)
            if not services:
                continue
            start = service_day_start(service_date)
            lo = int((after.astimezone(timezone.utc) - start).total_seconds())
            hi = lo + window_minutes * 60
            if hi < 0:
                continue
            marks = ",".join("?" * len(services))
            self._continuations()
            sql = ("SELECT o.trip_id AS t1, o.dep AS dep1, c.via, c.t2, c.dep2"
                   " FROM stop_times o JOIN temp.continues c ON c.t1 = o.trip_id"
                   " JOIN trips a ON a.trip_id = o.trip_id"
                   " JOIN routes r ON r.route_id = a.route_id"
                   " JOIN trips b ON b.trip_id = c.t2"
                   " JOIN stop_times d ON d.trip_id = c.t2 AND d.station_id = ?"
                   " WHERE o.station_id = ? AND o.dep BETWEEN ? AND ? AND o.seq < c.last_seq"
                   " AND c.via <> ?"
                   f" AND a.service_id IN ({marks}) AND b.service_id IN ({marks})"  # nosec B608  # reviewed
                   + ("" if include_replacement else " AND r.replacement = 0") +
                   " GROUP BY o.trip_id ORDER BY o.dep LIMIT ?")
            rows = self.db.execute(sql, (destination_id, origin_id, max(lo, 0), hi,
                                         destination_id, *services, *services,
                                         limit)).fetchall()
            for r in rows:
                leg1 = self._trip_leg(r["t1"], origin_id, r["via"], start, r["dep1"],
                                      include_replacement)
                leg2 = self._trip_leg(r["t2"], r["via"], destination_id, start, r["dep2"],
                                      include_replacement)
                if leg1 and leg2 and Journey((leg1, leg2)).stays_on[0]:
                    pairs.append((leg1, leg2))
        pairs.sort(key=lambda p: (p[0].departs, p[1].arrives))
        return pairs[:limit]

    def _continuations(self):
        """Which trip the same train (block) carries on as, where one ends and the next
        starts at the same station within STAY_ON_SECONDS. Worked out once, into a
        temporary table (the timetable file itself is read-only)."""
        if getattr(self, "_have_continuations", False):
            return
        ends = {}
        for r in self.db.execute(
                "SELECT t.trip_id, t.block_id, t.service_id,"
                " MIN(st.seq) AS first_seq, MAX(st.seq) AS last_seq"
                " FROM trips t JOIN stop_times st ON st.trip_id = t.trip_id"
                " WHERE t.block_id IS NOT NULL GROUP BY t.trip_id"):
            ends[r["trip_id"]] = r
        stops = {}
        for r in self.db.execute(
                "SELECT st.trip_id, st.seq, st.station_id, st.arr, st.dep FROM stop_times st"
                " JOIN trips t ON t.trip_id = st.trip_id WHERE t.block_id IS NOT NULL"):
            e = ends.get(r["trip_id"])
            if e is not None and r["seq"] in (e["first_seq"], e["last_seq"]):
                stops[(r["trip_id"], r["seq"])] = r
        by_block = {}
        for e in ends.values():
            first = stops.get((e["trip_id"], e["first_seq"]))
            last = stops.get((e["trip_id"], e["last_seq"]))
            if first and last:
                by_block.setdefault((e["block_id"], e["service_id"]), []).append(
                    (first["dep"], e["trip_id"], first["station_id"], last["station_id"],
                     last["arr"], e["last_seq"]))
        rows = []
        for trips in by_block.values():
            trips.sort()
            for this, after in zip(trips, trips[1:]):
                if this[3] == after[2] and 0 <= after[0] - this[4] <= self.STAY_ON_SECONDS:
                    rows.append((this[1], after[1], this[3], after[0], this[5]))
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS continues (t1 TEXT PRIMARY KEY,"
                        " t2 TEXT, via TEXT, dep2 INTEGER, last_seq INTEGER)")
        self.db.executemany("INSERT OR REPLACE INTO temp.continues VALUES (?,?,?,?,?)", rows)
        self._have_continuations = True

    def _trip_leg(self, trip_id, origin_id, destination_id, start, dep, include_replacement):
        """The leg of one trip between two stations, leaving at `dep` seconds."""
        when = start + timedelta(seconds=dep)
        return next((leg for leg in self._legs(origin_id, destination_id, when, 0, 50,
                                               include_replacement)
                     if leg.trip_id == trip_id), None)

    def _departures(self, origin_id, after, window_minutes, limit, include_replacement):
        """Trips leaving the origin in the window, with the stations they call at next."""
        out = []
        local = after.astimezone(TZ)
        for service_date in (local.date() - timedelta(days=1), local.date()):
            services = self.services_on(service_date)
            if not services:
                continue
            start = service_day_start(service_date)
            lo = int((after.astimezone(timezone.utc) - start).total_seconds())
            hi = lo + window_minutes * 60
            if hi < 0:
                continue
            marks = ",".join("?" * len(services))
            sql = ("SELECT o.trip_id, o.dep, o.seq FROM stop_times o"
                   " JOIN trips t ON t.trip_id = o.trip_id"
                   " JOIN routes r ON r.route_id = t.route_id"
                   " WHERE o.station_id = ? AND o.dep BETWEEN ? AND ?"
                   f" AND t.service_id IN ({marks})"  # nosec B608  # reviewed
                   + ("" if include_replacement else " AND r.replacement = 0") +
                   " ORDER BY o.dep LIMIT ?")
            for r in self.db.execute(sql, (origin_id, max(lo, 0), hi, *services, limit)):
                calls = [(c["station_id"], (start + timedelta(seconds=c["arr"])).astimezone(TZ))
                         for c in self.db.execute(
                             "SELECT station_id, arr FROM stop_times WHERE trip_id=? AND seq>?"
                             " AND station_id IS NOT NULL ORDER BY seq", (r["trip_id"], r["seq"]))]
                out.append(((start + timedelta(seconds=r["dep"])).astimezone(TZ), calls))
        out.sort(key=lambda x: x[0])
        return out[:limit]

    def departures(self, station_id, after, limit=8, window_minutes=120, line=None):
        """The next trains leaving a station, soonest first, as Legs whose destination
        is where each train ends. line: only that line (e.g. 'Belgrave')."""
        out = []
        local = after.astimezone(TZ)
        for service_date in (local.date() - timedelta(days=1), local.date()):
            services = self.services_on(service_date)
            if not services:
                continue
            start = service_day_start(service_date)
            lo = int((after.astimezone(timezone.utc) - start).total_seconds())
            hi = lo + window_minutes * 60
            if hi < 0:
                continue
            marks = ",".join("?" * len(services))
            sql = ("SELECT o.trip_id, o.dep, o.seq, t.headsign, t.block_id, r.line,"
                   " r.replacement, r.network, s.platform,"
                   " (SELECT l.station_id FROM stop_times l WHERE l.trip_id = o.trip_id"
                   "  ORDER BY l.seq DESC LIMIT 1) AS last_station,"
                   " (SELECT l.arr FROM stop_times l WHERE l.trip_id = o.trip_id"
                   "  ORDER BY l.seq DESC LIMIT 1) AS last_arr,"
                   " (SELECT MAX(l.seq) FROM stop_times l WHERE l.trip_id = o.trip_id)"
                   "  AS last_seq"
                   " FROM stop_times o JOIN trips t ON t.trip_id = o.trip_id"
                   " JOIN routes r ON r.route_id = t.route_id"
                   " LEFT JOIN stops s ON s.stop_id = o.stop_id"
                   " WHERE o.station_id = ? AND o.dep BETWEEN ? AND ?"
                   f" AND t.service_id IN ({marks})"  # nosec B608  # reviewed
                   + (" AND r.line = ?" if line else "") +
                   " ORDER BY o.dep LIMIT ?")
            params = [station_id, max(lo, 0), hi, *services] + ([line] if line else []) + [limit * 2]
            here = self.station(station_id)
            for r in self.db.execute(sql, params):
                if r["seq"] == r["last_seq"]:
                    continue                       # arrives here and ends: not a departure
                end = self.station(r["last_station"])
                out.append(Leg(r["trip_id"], r["line"], r["headsign"] or "", bool(r["replacement"]),
                               here.name if here else station_id, end.name if end else "",
                               (start + timedelta(seconds=r["dep"])).astimezone(TZ),
                               (start + timedelta(seconds=r["last_arr"])).astimezone(TZ),
                               r["platform"] or "", service_date, False, True, station_id,
                               r["last_station"] or "", r["seq"], r["last_seq"], r["network"],
                               r["block_id"]))
        out.sort(key=lambda leg: leg.departs)
        return out[:limit]

    def lines(self):
        """{line name: (network, [route_ids])}, ordinary trains only."""
        out = {}
        for r in self.db.execute("SELECT line, network, route_id FROM routes WHERE replacement = 0"
                                 " ORDER BY line"):
            out.setdefault(r["line"], (r["network"], []))[1].append(r["route_id"])
        return out

    @property
    def hubs(self):
        """Interchange stations (served by several lines), from the build."""
        if getattr(self, "_hubs", None) is None:
            try:
                self._hubs = {r[0] for r in self.db.execute("SELECT station_id FROM hubs")}
            except sqlite3.OperationalError:          # a database built before hubs existed
                self._hubs = set()
        return self._hubs

    def _gap_ok(self, leg1, leg2):
        """Is there time to change from leg1 to leg2 (or is it the same train)?"""
        if Journey((leg1, leg2)).stays_on[0]:
            return True
        needed = (self.MIN_CHANGE if leg1.network == leg2.network
                  else self.MIN_CROSS_NETWORK_CHANGE)
        return leg2.departs - leg1.arrives >= needed

    def _two_change(self, origin_id, destination_id, after, window_minutes,
                    include_replacement, departures=10):
        """Trips with two changes, changing first at an interchange: e.g. V/Line from
        Deer Park to Footscray, Metro to Flinders Street, Metro to Richmond."""
        found, tried = [], {}
        for _, calls in self._departures(origin_id, after, window_minutes, departures,
                                         include_replacement):
            for station_id, arrives in calls:
                if station_id in (origin_id, destination_id) or station_id not in self.hubs:
                    continue
                first = [leg for leg in self._legs(origin_id, station_id, after, window_minutes,
                                                   departures * 2, include_replacement)
                         if leg.arrives == arrives]
                if not first:
                    continue
                leg1 = first[0]
                key = (station_id, leg1.arrives, leg1.network)
                if key not in tried:
                    rest = self.journeys(station_id, destination_id, leg1.arrives,
                                         window_minutes=90, limit=4,
                                         include_replacement=include_replacement,
                                         max_changes=1)
                    tried[key] = next((j for j in rest if j.changes == 1
                                       and self._gap_ok(leg1, j.legs[0])), None)
                if tried[key]:
                    found.append(Journey((leg1,) + tried[key].legs))
        return found

    def journeys(self, origin_id, destination_id, after, window_minutes=120, limit=5,
                 include_replacement=True, max_changes=2):
        """Ways to get from origin to destination leaving at or after `after` (an aware
        datetime): direct trains, trips with one change and (if max_changes >= 2) with
        two, the first at an interchange.
        Returns the journeys no other option beats (leaves no earlier, arrives no later,
        no more changes), soonest departure first."""
        if after.tzinfo is None:
            raise ValueError("'after' must be timezone-aware")
        if origin_id == destination_id:
            return []
        # Each search below stops at its own limit. A later train found by one (a rare
        # V/Line) mustn't be listed past the point where another (frequent Metro trains)
        # stopped looking, or the list would skip trains: keep only options up to the
        # earliest such cut-off.
        horizon = None

        def covered(found, wanted, departs):
            nonlocal horizon
            if found and len(found) >= wanted:
                last = departs(found[-1])
                horizon = last if horizon is None else min(horizon, last)
            return found

        direct = covered(self._legs(origin_id, destination_id, after, window_minutes,
                                    limit * 2, include_replacement), limit * 2,
                         lambda leg: leg.departs)
        through = covered(self._through(origin_id, destination_id, after, window_minutes,
                                        limit, include_replacement), limit,
                          lambda pair: pair[0].departs)
        options = [Journey((leg,)) for leg in direct] + [Journey(pair) for pair in through]
        if max_changes >= 1:
            feeders = self._feeders(destination_id)
            leaving = covered(self._departures(origin_id, after, window_minutes, limit * 3,
                                               include_replacement), limit * 3,
                              lambda d: d[0])
            # Latest departures first: a later train that gets there sooner (with at
            # most one change) beats an earlier one, so each search can stop sooner.
            for leaves, calls in sorted(leaving, key=lambda d: d[0], reverse=True):
                beat = min((j.arrives for j in options
                            if j.departs >= leaves and j.changes <= 1), default=None)
                best, leg1 = None, None
                for station_id, arrives in calls:
                    if beat is not None and arrives >= beat:
                        break                     # can't beat a train already found
                    if station_id in (origin_id, destination_id) or (
                            station_id not in feeders and station_id not in self.hubs):
                        continue
                    # The onward ride: one train, or (at a hub, where city trains do
                    # this) one train that changes number on the way.
                    onward = [(leg,) for leg in self._legs(station_id, destination_id,
                                                           arrives, 90, 8,
                                                           include_replacement)]
                    if station_id in self.hubs:
                        onward += self._through(station_id, destination_id, arrives,
                                                90, 4, include_replacement)
                    if not onward:
                        continue
                    leg1 = next((leg for leg in self._legs(origin_id, station_id, leaves, 0,
                                                           50, include_replacement)
                                 if leg.arrives == arrives), None)
                    if leg1 is None:
                        continue
                    for rest in onward:
                        # No gap is needed only when it is the same train carrying on.
                        if rest[0].trip_id == leg1.trip_id or not self._gap_ok(leg1, rest[0]):
                            continue
                        candidate = Journey((leg1,) + tuple(rest))
                        if candidate.changes > 1:
                            continue
                        if best is None or (candidate.arrives, len(candidate.legs)) < \
                                (best.arrives, len(best.legs)):
                            best = candidate
                    if best is not None:
                        beat = best.arrives if beat is None else min(beat, best.arrives)
                if best:
                    options.append(best)
        # Two changes only when nothing simpler leaves soon (typical of V/Line towns
        # and outer suburbs); city trips almost never need them, and the search costs.
        soon = after + self.TWO_CHANGE_WHEN_NOTHING_WITHIN
        if max_changes >= 2 and not any(j.departs <= soon for j in self._best(options)):
            options += self._two_change(origin_id, destination_id, after, window_minutes,
                                        include_replacement)
        if horizon is not None:
            options = [j for j in options if j.departs <= horizon]
        return self._best(options)[:limit]

    @staticmethod
    def _best(options):
        """Drop journeys another option beats on every count."""
        unique = {}
        for j in sorted(options, key=lambda j: j.changes):
            # Same times and number of changes by another route: keep the first found.
            unique.setdefault((j.departs, j.arrives, j.changes), j)
        options = list(unique.values())
        keep = []
        for j in options:
            beaten = any(o is not j and o.departs >= j.departs and o.arrives <= j.arrives
                         and o.changes <= j.changes
                         and (o.departs, -o.arrives.timestamp(), -o.changes)
                         != (j.departs, -j.arrives.timestamp(), -j.changes)
                         for o in options)
            if not beaten:
                keep.append(j)
        return sorted(keep, key=lambda j: (j.departs, j.arrives))

    def trip_stops(self, trip_id, service_date):
        """Every call of a trip, in order, with times."""
        start = service_day_start(service_date)
        return [{"station": r["name"] or r["stop_name"], "station_id": r["station_id"],
                 "platform": r["platform"], "stop_id": r["stop_id"],
                 "arrives": (start + timedelta(seconds=r["arr"])).astimezone(TZ),
                 "departs": (start + timedelta(seconds=r["dep"])).astimezone(TZ)}
                for r in self.db.execute(
                    "SELECT st.*, stn.name, s.name AS stop_name, s.platform FROM stop_times st"
                    " LEFT JOIN stations stn ON stn.station_id = st.station_id"
                    " LEFT JOIN stops s ON s.stop_id = st.stop_id"
                    " WHERE st.trip_id=? ORDER BY st.seq", (trip_id,))]
