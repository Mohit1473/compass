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
import hashlib
import io
import math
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
CREATE TABLE stations (station_id TEXT PRIMARY KEY, name TEXT NOT NULL, lat REAL, lon REAL,
                       mode TEXT NOT NULL DEFAULT 'train');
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
CREATE TABLE service_alias (service_id TEXT PRIMARY KEY, same_as TEXT NOT NULL);
CREATE TABLE trip_alias (trip_id TEXT PRIMARY KEY, same_as TEXT NOT NULL);
CREATE TABLE walks (a TEXT NOT NULL, b TEXT NOT NULL, seconds INTEGER NOT NULL,
                    PRIMARY KEY (a, b));
CREATE TABLE segments (line TEXT NOT NULL, network TEXT NOT NULL, a TEXT NOT NULL,
                       b TEXT NOT NULL, PRIMARY KEY (line, a, b));
"""
INDEXES = """
CREATE INDEX st_station_dep ON stop_times (station_id, dep);
CREATE INDEX st_trip_seq ON stop_times (trip_id, seq);
CREATE INDEX sd_date ON service_dates (date);
CREATE INDEX trips_block ON trips (block_id);
"""
# A station served by at least this many lines counts as an interchange.
HUB_MIN_LINES = 4
# So does one with two lines where at least this many trains start or end: branch-line
# trains stop short there (Camberwell for Alamein, Newport for Williamstown).
HUB_MIN_ENDS = 20
# Places this close are linked by a walk (a tram stop beside a station, the corners of
# one intersection). Walking time: straight line x 1.3 for real streets, at 1.2 m/s,
# plus a minute to cross roads and find the platform.
WALK_MAX_METRES = 250
WALK_DETOUR, WALK_SPEED, WALK_EXTRA = 1.3, 1.2, 60

# Feed number in PTV route IDs ("aus:vic:vic-01-ART:") -> network name.
NETWORKS = {"01": "V/Line", "02": "Metro", "03": "Tram"}
# GTFS route_type -> how Compass names the mode.
MODES = {"0": "tram", "2": "train"}

WANTED = ("routes.txt", "stops.txt", "trips.txt", "stop_times.txt", "calendar.txt",
          "calendar_dates.txt")

# Everyday names people use that differ from the official station names.
ALIASES = {
    "the city": "Flinders Street", "city": "Flinders Street", "flinders": "Flinders Street",
    "spencer street": "Southern Cross", "southern x": "Southern Cross",
    "melb central": "Melbourne Central", "mc": "Melbourne Central",
    "jolimont mcg": "Jolimont", "mcg": "Jolimont",
    "melbourne uni": "Melbourne University/Swanston St", "unimelb": "Melbourne University/Swanston St",
    "uni of melbourne": "Melbourne University/Swanston St",
    "melb uni": "Melbourne University/Swanston St", "mlb uni": "Melbourne University/Swanston St",
    "mlb central": "Melbourne Central", "sx": "Southern Cross", "fss": "Flinders Street",
}


def seconds(hhmmss):
    h, m, s = (int(x) for x in hhmmss.strip().split(":"))
    return h * 3600 + m * 60 + s


def short_name(name):
    """'Flinders Street Railway Station' -> 'Flinders Street';
    'St Albans Railway Station (St Albans)' -> 'St Albans'."""
    name = re.sub(r"\s*\([^)]*\)$", "", name.strip())
    return re.sub(r"\s+(Railway\s+)?Station$", "", name)


def tram_stop_name(name):
    """PTV's newer feeds give city tram stops a parent named number-first
    ("11-Collins St/Swanston St", "D14-Southern Cross Station/Collins St"); write it the
    way the stops themselves are named: 'Collins St/Swanston St #11'."""
    name = " ".join(name.split())
    m = re.match(r"^([A-Za-z]?\d+[A-Za-z]?)-(\S.*)$", name)
    return f"{m[2]} #{m[1]}" if m else name


def runs_between(cal, added, lo, hi):
    """Whether a service runs on any day from lo to hi (YYYYMMDD strings), from its
    calendar row (or None) and the dates calendar_dates adds. Removed dates are ignored,
    so a service is only ever kept too readily, never dropped wrongly."""
    if any(lo <= d <= hi for d in added):
        return True
    if not cal:
        return False
    first, last = max(cal["start_date"], lo), min(cal["end_date"], hi)
    if first > last:
        return False
    day = datetime.strptime(first, "%Y%m%d").date()
    end = datetime.strptime(last, "%Y%m%d").date()
    flags = [cal[d] for d in ("monday", "tuesday", "wednesday", "thursday", "friday",
                              "saturday", "sunday")]
    for _ in range(7):                      # a week covers every weekday
        if day > end:
            return False
        if flags[day.weekday()] == "1":
            return True
        day += timedelta(days=1)
    return False


def tram_stop_id(name):
    """Tram stops have no parent station; the two sides of the road share a name
    ("Glenferrie Rd/Wattletree Rd #45"), so the pair becomes one place."""
    return "tram:" + re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def feed_code(route_ids):
    """'01' for V/Line, '02' for Metro, from the route IDs; '' if they don't say."""
    for rid in route_ids:
        m = re.search(r"vic-(\d\d)-", rid)
        if m:
            return m[1]
    return ""


# ---- building ------------------------------------------------------------------
def build(zip_paths, db_path, since=None, until=None):
    """Build the timetable database from one GTFS zip or a list of them (Metro, V/Line
    and trams together). With `since` (a date), days before it are left out; with `until`,
    days after it (PTV's feeds can run months ahead). Returns a summary dict."""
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
                    network = _load_feed(z, db, index, many, stations, used, starts, ends,
                                         since, until)
                    networks.append(network)
            db.executemany("INSERT INTO stations VALUES (?,?,?,?,?)",
                           [v for k, v in stations.items() if k in used])
            db.executemany("INSERT INTO walks VALUES (?,?,?)",
                           _walks([v for k, v in stations.items() if k in used]))
            db.executescript(INDEXES)
            # Interchanges: stations served by several lines. Two-change trips only
            # change at these, which keeps the search fast and the advice sensible.
            db.execute(
                "INSERT INTO hubs SELECT st.station_id, COUNT(DISTINCT r.line) FROM stop_times st"
                " JOIN trips t USING (trip_id) JOIN routes r USING (route_id)"
                " WHERE r.replacement = 0 AND st.station_id IN"
                " (SELECT station_id FROM stations WHERE mode = 'train')"
                " GROUP BY st.station_id HAVING COUNT(DISTINCT r.line) >= ?"
                " OR (COUNT(DISTINCT r.line) >= 2 AND SUM(st.seq IN"
                "  ((SELECT MIN(seq) FROM stop_times f WHERE f.trip_id = st.trip_id),"
                "   (SELECT MAX(seq) FROM stop_times l WHERE l.trip_id = st.trip_id))) >= ?)",
                (HUB_MIN_LINES, HUB_MIN_ENDS))
            # The network map: each line's stretches between neighbouring stops.
            db.executemany("INSERT INTO segments VALUES (?,?,?,?)", segments(db))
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


def _load_feed(z, db, index, many, stations, used, starts, ends, since=None, until=None):
    """Load one GTFS zip into the open database. Returns its network name.

    Two size savings matter for trams, whose feed repeats every trip for every day
    (157,000 trips, 7 million stop times): days that run exactly the same trips are
    stored once, with the others pointing at that copy (service_alias), and with
    `since`, days already past are skipped."""
    def rows(name):
        with z.open(name) as f:
            yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))

    routes = list(rows("routes.txt"))
    code = feed_code(r["route_id"] for r in routes)
    network = NETWORKS.get(code, "Metro" if index == 0 else f"Network {index + 1}")
    prefix = f"{code or index + 1}:" if many else ""
    mode = MODES.get(routes[0].get("route_type", "2") if routes else "2", "train")

    stop_station = {}
    for r in rows("stops.txt"):
        if r.get("location_type") == "1":
            name = (tram_stop_name(r["stop_name"]) if mode == "tram"
                    else short_name(r["stop_name"]))
            stations.setdefault(r["stop_id"], (r["stop_id"], name,
                                               float(r["stop_lat"]), float(r["stop_lon"]), mode))
    stops = []
    for r in rows("stops.txt"):
        if r.get("location_type", "") in ("", "0"):
            parent = r.get("parent_station") or None
            if parent is None and mode == "tram":
                parent = tram_stop_id(r["stop_name"])
                stations.setdefault(parent, (parent, r["stop_name"].strip(),
                                             float(r["stop_lat"]), float(r["stop_lon"]), mode))
            stop_station[r["stop_id"]] = parent
            stops.append((r["stop_id"], parent, r["stop_name"], r.get("platform_code") or None))
    # Platforms both networks use appear in both feeds: keep the first copy.
    db.executemany("INSERT OR IGNORE INTO stops VALUES (?,?,?,?)", stops)
    db.executemany("INSERT INTO routes VALUES (?,?,?,?,?,?)", [
        (r["route_id"],
         f"Route {r['route_short_name']}" if mode == "tram"
         else r["route_short_name"] if "-R:" not in r["route_id"]
         else r["route_long_name"].replace(" Line", ""), r["route_long_name"],
         1 if "-R:" in r["route_id"] or "Replacement" in r["route_short_name"] else 0,
         r.get("route_color"), network) for r in routes])

    # Which days each service runs, to skip the past and merge repeated days.
    day_cols = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    cal = list(rows("calendar.txt"))
    extra = list(rows("calendar_dates.txt"))
    cutoff = since.strftime("%Y%m%d") if since else "00000000"
    horizon = until.strftime("%Y%m%d") if until else "99999999"
    cal_by_id = {r["service_id"]: r for r in cal}
    added = {}
    for r in extra:
        if r["exception_type"] == "1":
            added.setdefault(r["service_id"], []).append(r["date"])
    current = {sid for sid in set(cal_by_id) | set(added)
               if runs_between(cal_by_id.get(sid), added.get(sid, ()), cutoff, horizon)}

    trips = [r for r in rows("trips.txt") if r["service_id"] in current]
    same_as, trip_same_as = _repeated_days(z, trips)
    kept = {r["trip_id"] for r in trips if r["service_id"] not in same_as}
    # block_id names the physical train; feeds are prefixed so blocks never collide.
    db.executemany("INSERT INTO trips VALUES (?,?,?,?,?,?)", [
        (r["trip_id"], r["route_id"], prefix + r["service_id"], r.get("trip_headsign"),
         int(r["direction_id"]) if r.get("direction_id") else None,
         (prefix + r["block_id"]) if r.get("block_id") else None)
        for r in trips if r["trip_id"] in kept])
    db.executemany("INSERT INTO service_alias VALUES (?,?)",
                   [(prefix + sid, prefix + canon) for sid, canon in same_as.items()])
    # Live feeds name each day's own copy of a trip: remember which stored trip it is.
    db.executemany("INSERT OR IGNORE INTO trip_alias VALUES (?,?)", trip_same_as.items())
    batch = []
    for r in rows("stop_times.txt"):
        if r["trip_id"] not in kept:
            continue
        station = stop_station.get(r["stop_id"])
        used.add(station)
        batch.append((r["trip_id"], int(r["stop_sequence"]), r["stop_id"], station,
                      seconds(r["arrival_time"]), seconds(r["departure_time"])))
        if len(batch) >= 50_000:
            db.executemany("INSERT INTO stop_times VALUES (?,?,?,?,?,?)", batch)
            batch.clear()
    db.executemany("INSERT INTO stop_times VALUES (?,?,?,?,?,?)", batch)
    db.executemany("INSERT INTO services VALUES (?,?,?,?)", [
        (prefix + r["service_id"], "".join(r[d] for d in day_cols), r["start_date"],
         r["end_date"]) for r in cal if r["service_id"] in current])
    db.executemany("INSERT INTO service_dates VALUES (?,?,?)", [
        (prefix + r["service_id"], r["date"], int(r["exception_type"]))
        for r in extra if r["service_id"] in current])
    if cal:
        starts.append(max(min(r["start_date"] for r in cal), cutoff))
        ends.append(min(max(r["end_date"] for r in cal), horizon))
    return network


def segments(db):
    """[(line, network, a, b)]: every pair of neighbouring stops some trip of a line runs
    between (a < b), for drawing the network map. Replacement buses are left out. One
    pass over the timetable, in trip order (about 5 seconds for all of Victoria)."""
    lines = {r[0]: (r[1], r[2]) for r in db.execute(
        "SELECT t.trip_id, r.line, r.network FROM trips t JOIN routes r USING (route_id)"
        " WHERE r.replacement = 0")}
    found, prev_trip, prev_station = set(), None, None
    for trip, station in db.execute("SELECT trip_id, station_id FROM stop_times"
                                    " ORDER BY trip_id, seq"):
        if trip == prev_trip and station and prev_station and station != prev_station \
                and trip in lines:
            line, network = lines[trip]
            found.add((line, network, min(station, prev_station), max(station, prev_station)))
        prev_trip, prev_station = trip, station
    return sorted(found)


def metres_between(lat1, lon1, lat2, lon2):
    """Straight-line distance in metres (fine at walking distances)."""
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6_371_000 * math.hypot(x, y)


def _walks(places):
    """(a, b, seconds) both ways for places within WALK_MAX_METRES of each other. That
    includes the two pairs of joined stations where the Metro Tunnel meets the other
    lines: Flinders Street and Town Hall, Melbourne Central and State Library."""
    out = []
    cells = {}
    for p in places:                       # a coarse grid keeps this fast
        cells.setdefault((round(p[2] * 200), round(p[3] * 200)), []).append(p)
    for (cy, cx), here in cells.items():
        near = [q for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                for q in cells.get((cy + dy, cx + dx), [])]
        for a in here:
            for b in near:
                if a[0] >= b[0]:
                    continue
                m = metres_between(a[2], a[3], b[2], b[3])
                if m <= WALK_MAX_METRES:
                    secs = int(m * WALK_DETOUR / WALK_SPEED + WALK_EXTRA)
                    out += [(a[0], b[0], secs), (b[0], a[0], secs)]
    return out


def _repeated_days(z, trips):
    """({service_id: the service it repeats exactly}, {trip_id: the stored trip it
    repeats}): same routes, directions, headsigns and stop times. Fingerprints are built
    while streaming stop_times, so memory stays small however big the feed is."""
    wanted = {r["trip_id"] for r in trips}
    digest = {}
    with z.open("stop_times.txt") as f:
        reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig"))
        head = next(reader)
        ti, si, ai, di, qi = (head.index(c) for c in ("trip_id", "stop_id", "arrival_time",
                                                      "departure_time", "stop_sequence"))
        for row in reader:
            tid = row[ti]
            if tid not in wanted:
                continue
            h = digest.get(tid)
            if h is None:
                h = digest[tid] = hashlib.blake2b(digest_size=16)
            h.update(f"{row[qi]}|{row[si]}|{row[ai]}|{row[di]};".encode())
    by_service, fingerprint = {}, {}
    for r in trips:
        trip = hashlib.blake2b(
            f"{r['route_id']}|{r.get('direction_id')}|{r.get('trip_headsign')}|".encode()
            + digest.get(r["trip_id"], hashlib.blake2b()).digest(), digest_size=16).digest()
        fingerprint[r["trip_id"]] = trip
        by_service.setdefault(r["service_id"], []).append((trip, r["trip_id"]))
    first, same_as = {}, {}
    for sid in sorted(by_service):
        key = hashlib.blake2b(b"".join(sorted(t for t, _ in by_service[sid]))).digest()
        if key in first:
            same_as[sid] = first[key]
        else:
            first[key] = sid
    trip_same_as = {}
    for sid, canon in same_as.items():
        stored = {t: tid for t, tid in by_service[canon]}
        for t, tid in by_service[sid]:
            if t in stored:
                trip_same_as[tid] = stored[t]
    return same_as, trip_same_as


# ---- querying ------------------------------------------------------------------
@dataclass(frozen=True)
class Station:
    station_id: str
    name: str
    lat: float
    lon: float
    mode: str = "train"            # "train" or "tram"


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
    # A walk before the first leg or after the last: (from place, to place, seconds).
    walk_before: tuple | None = None
    walk_after: tuple | None = None

    @property
    def departs(self):
        """When to leave the origin (before any walk to the first stop)."""
        walk = self.walk_before[2] if self.walk_before else 0
        return self.legs[0].departs - timedelta(seconds=walk)

    @property
    def arrives(self):
        """When you reach the destination (after any walk from the last stop)."""
        walk = self.walk_after[2] if self.walk_after else 0
        return self.legs[-1].arrives + timedelta(seconds=walk)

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
            joined = (a.last_stop and b.first_stop and a.to_station_id == b.from_station_id
                      and (b.departs - a.arrives) <= timedelta(minutes=3))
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


def _sounds(text):
    """How a name sounds, roughly: vowels after the first letter dropped, double letters
    single, 'ck' as 'k', 'ph' as 'f'. "glenfery" and "Glenferrie" both give "glnfr", so a
    spelling from the sound finds the station."""
    s = _normalise(text).replace(" ", "").replace("ck", "k").replace("ph", "f")
    return re.sub(r"(.)\1+", r"\1", s[:1] + re.sub(r"[aeiouy]", "", s[1:]))


def _normalise(text):
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(r"\b(railway station|train station|station|stn)\b", " ", text)
    text = re.sub(r"\bst\b", "street", text)
    text = re.sub(r"\bnth\b", "north", text)
    return re.sub(r"\s+", " ", text).strip()


# Street types as people type them, and as PTV writes them in tram stop names.
STREET_TYPES = {"street": "st", "st": "st", "road": "rd", "rd": "rd", "avenue": "ave",
                "ave": "ave", "av": "ave", "parade": "pde", "pde": "pde", "highway": "hwy",
                "hwy": "hwy", "boulevard": "bvd", "blvd": "bvd", "bvd": "bvd",
                "esplanade": "esp", "esp": "esp", "drive": "dr", "dr": "dr", "grove": "gr",
                "gr": "gr", "crescent": "cres", "cres": "cres", "terrace": "tce", "tce": "tce",
                "place": "pl", "pl": "pl", "court": "ct", "ct": "ct", "way": "way",
                "lane": "la", "la": "la"}
# Tram stops on one street further apart than this are on separate stretches (Collins
# St in the city, and the Collins St in Thornbury).
STREET_GAP_METRES = 700


def street_key(text):
    """'Collins Street' -> 'collins st'; None if it doesn't end in a street type."""
    words = re.sub(r"[^a-z0-9' ]", " ", text.lower()).split()
    if len(words) < 2 or words[-1] not in STREET_TYPES:
        return None
    return " ".join(words[:-1] + [STREET_TYPES[words[-1]]])


# Words that don't tell two tram stops apart.
_GENERIC = {"st", "rd", "street", "road", "ave", "av", "pde", "hwy", "station", "stop",
            "and", "the", "at", "corner", "of", "cnr", "tram", "nr", "near"}


def _words(norm):
    return {w for w in norm.split() if w not in _GENERIC and not w.isdigit()}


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
        self._stations = [Station(r["station_id"], r["name"], r["lat"], r["lon"],
                                  r["mode"] if "mode" in r.keys() else "train")
                          for r in self.db.execute("SELECT * FROM stations ORDER BY name")]
        self._by_norm = {_normalise(s.name): s for s in self._stations}

    # -- stations
    @property
    def stations(self):
        return list(self._stations)

    def station(self, station_id):
        return self._by_id().get(station_id)

    # Below this a match is a guess ("airport" -> "Aircraft"), so it isn't offered.
    MIN_MATCH = 0.65

    def street_stops(self, text):
        """The tram stops on a street, for a bare street name ('Collins Street'):
        (the stops on its main stretch, in order from one end to the other; how many
        other stops share the street's name elsewhere). ([], 0) if it isn't a street
        with tram stops."""
        key = street_key(text)
        if key is None:
            return [], 0
        found = [s for s in self._stations if s.mode == "tram" and any(
            street_key(part) == key for part in s.name.split(" #")[0].split("/"))]
        if not found:
            return [], 0
        groups = []                                  # stretches: stops chained by gaps
        for stop in found:
            near = [g for g in groups if any(
                metres_between(stop.lat, stop.lon, o.lat, o.lon) <= STREET_GAP_METRES
                for o in g)]
            merged = [stop] + [o for g in near for o in g]
            groups = [g for g in groups if g not in near] + [merged]
        main = max(groups, key=len)
        # Order along the street: from one end (the stop furthest from the others).
        end = max(main, key=lambda a: max(metres_between(a.lat, a.lon, b.lat, b.lon)
                                          for b in main))
        main.sort(key=lambda s: (metres_between(end.lat, end.lon, s.lat, s.lon), s.name))
        return main, len(found) - len(main)

    def find_station(self, text, limit=5):
        """Best matches for what someone typed, best first, as (station, score 0-1).
        Handles 'Flinders St', 'flinders street station', common nicknames and typos."""
        query = _normalise(text)
        if not query:
            return []
        query = _normalise(ALIASES.get(query, query))
        words = _words(query)
        sound = _sounds(query)
        scored = []
        for norm, station in self._by_norm.items():
            tram = station.mode == "tram"
            if norm == query:
                score = 1.0
            elif tram and norm.startswith(query) and norm[len(query):len(query) + 1] in ("", " "):
                # Streets in the order PTV names the stop ("Glenferrie Rd/Wattletree Rd"
                # for "Glenferrie Rd/Wattletree Rd #45"): the stop meant.
                score = 0.95 if len(words) >= 2 else 0.72
            elif norm.startswith(query) or query.startswith(norm):
                score = 0.9 - 0.01 * abs(len(norm) - len(query))
            elif query in norm:
                # A suburb's name inside a street's ("St Kilda" in "Alma Rd/St Kilda Rd")
                # isn't a match: the suburb's nearest station is used instead.
                score = 0.6 if tram else 0.8
            elif len(words) >= 2 and words <= _words(norm):
                # Every street named, in any order ("Swanston St/Collins St" finds
                # "Collins St/Swanston St #11").
                score = 0.86
            else:
                ratio = difflib.SequenceMatcher(None, query, norm).ratio()
                score = ratio * 0.85
                if len(query) >= 4 and sound and _sounds(norm) == sound:
                    # Spelt the way it sounds ("glenfery"): a good match, the closer
                    # spelling first when two names sound alike ("larra": Lara, Lalor).
                    score = max(score, 0.75 + 0.1 * ratio)
            scored.append((score, station))
        scored.sort(key=lambda x: (-x[0], x[1].name))
        return [(s, round(score, 3)) for score, s in scored[:limit] if score >= self.MIN_MATCH]

    def suggest(self, text, limit=6):
        """Stations and tram stops for a search box, as someone types ('rich' ->
        Richmond): names starting with the text first, then names with a word starting
        with it, then names containing it, then close spellings. [(station, rank)]."""
        query = _normalise(text)
        if len(query) < 2:
            return []
        ranked = {}
        for norm, station in self._by_norm.items():
            if norm.startswith(query):
                rank = 3
            elif any(w.startswith(query) for w in norm.split()):
                rank = 2
            elif len(query) >= 3 and query in norm:
                rank = 1
            else:
                continue
            ranked[station.station_id] = (rank, station)
        if len(ranked) < limit and len(query) >= 4:      # typos: "glenfery", "rokbak"
            for station, score in self.find_station(text, limit=limit):
                ranked.setdefault(station.station_id, (score - 1, station))
        order = sorted(ranked.values(), key=lambda r: (-r[0], r[1].mode != "train",
                                                       len(r[1].name), r[1].name))
        return [(station, rank) for rank, station in order[:limit]]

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
        try:
            repeat = self.db.execute("SELECT same_as FROM trip_alias WHERE trip_id=?",
                                     (trip_id,)).fetchone()
        except sqlite3.OperationalError:                  # an older timetable
            repeat = None
        if repeat:
            return repeat[0], "repeat"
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
    def walks(self, station_id):
        """[(nearby place, walking seconds)], nearest first (empty for older timetables)."""
        if getattr(self, "_walk_map", None) is None:
            self._walk_map = {}
            try:
                for a, b, secs in self.db.execute("SELECT a, b, seconds FROM walks "
                                                  "ORDER BY a, seconds"):
                    self._walk_map.setdefault(a, []).append((b, secs))
            except sqlite3.OperationalError:
                pass
        return self._walk_map.get(station_id, [])

    def walk_seconds(self, a, b):
        """Walking time between two linked places; 0 for the same place, None if far."""
        if a == b:
            return 0
        return next((secs for other, secs in self.walks(a) if other == b), None)

    def station_mode(self, station_id):
        found = self._by_id().get(station_id)
        return found.mode if found else "train"

    def _by_id(self):
        if getattr(self, "_station_ids", None) is None:
            self._station_ids = {s.station_id: s for s in self._stations}
        return self._station_ids

    def _aliases(self):
        """{service: the stored service it repeats} (empty for older timetables)."""
        if getattr(self, "_alias_map", None) is None:
            try:
                self._alias_map = dict(self.db.execute(
                    "SELECT service_id, same_as FROM service_alias").fetchall())
            except sqlite3.OperationalError:
                self._alias_map = {}
        return self._alias_map

    def services_on(self, day):
        """Service IDs running on a date (repeated days mapped to their stored copy)."""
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
        aliases = self._aliases()
        return {aliases.get(sid, sid) for sid in running}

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
        walk = self.walk_seconds(leg1.to_station_id, leg2.from_station_id)
        if walk is None:
            return False
        needed = (self.MIN_CHANGE if leg1.network == leg2.network
                  else self.MIN_CROSS_NETWORK_CHANGE)
        return leg2.departs - leg1.arrives >= needed + timedelta(seconds=walk)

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
                    rest = self._journeys(station_id, destination_id, leg1.arrives,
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
        """Ways to get from origin to destination leaving at or after `after`, including
        a short walk at either end when the trip starts or ends by tram, or mixes trams
        and trains (a station's nearest tram stops). See _journeys for the rules."""
        found = self._journeys(origin_id, destination_id, after, window_minutes, limit,
                               include_replacement, max_changes)
        modes = {self.station_mode(origin_id), self.station_mode(destination_id)}
        # Between train stations, only the walk to a joined station (Town Hall is a few
        # minutes from Flinders Street): never a tram stop.
        walks = self._joined if modes == {"train"} else self._end_walks
        starts = [(origin_id, 0)] + walks(origin_id)
        ends = [(destination_id, 0)] + walks(destination_id)
        for o, w1 in starts:
            for d, w2 in ends:
                if (o, d) == (origin_id, destination_id) or o == d:
                    continue
                # Walking at both ends is rarely best; one change is enough with a walk.
                for j in self._journeys(o, d, after + timedelta(seconds=w1),
                                        window_minutes, limit, include_replacement,
                                        0 if w1 and w2 else min(max_changes, 1)):
                    found.append(Journey(j.legs, (origin_id, o, w1) if w1 else None,
                                         (d, destination_id, w2) if w2 else None))
        return self._best(found)[:limit]

    def _joined(self, station_id):
        """Train stations a short walk away: [(station, walking seconds)]."""
        return [w for w in self.walks(station_id) if self.station_mode(w[0]) == "train"]

    # Nearby stops tried at each end of a tram trip (nearest first).
    WALK_ENDS = 2

    def _end_walks(self, place_id):
        """Places to walk to or from at one end of a trip: the nearest two, and the
        nearest train station within a walk even when tram stops are nearer (RMIT's
        stop is 211 m from Melbourne Central: walking beats a one-stop tram ride)."""
        near = self.walks(place_id)
        picked = near[:self.WALK_ENDS]
        station = next((w for w in near[self.WALK_ENDS:]
                        if self.station_mode(w[0]) == "train"), None)
        return picked + [station] if station else picked

    def _journeys(self, origin_id, destination_id, after, window_minutes=120, limit=5,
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
            # Onward rides from each change point, fetched once for the whole search
            # (frequent trams would otherwise mean thousands of small lookups).
            onward_cache = {}

            def onward_from(via, ready):
                legs = onward_cache.get(via)
                if legs is None:
                    legs = onward_cache[via] = self._legs(
                        via, destination_id, after, window_minutes + 90, 400,
                        include_replacement)
                return [leg for leg in legs if leg.departs >= ready][:8]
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
                    if station_id in (origin_id, destination_id):
                        continue
                    # Change here, or walk to a place nearby (a tram stop beside a
                    # station) and change there.
                    vias = [(v, w) for v, w in [(station_id, 0)] + self.walks(station_id)
                            if v != destination_id and (v in feeders or v in self.hubs)]
                    onward = []
                    for via, walk in vias:
                        ready = arrives + timedelta(seconds=walk)
                        # The onward ride: one train, or (at a hub, where city trains
                        # do this) one train that changes number on the way.
                        onward += [(leg,) for leg in onward_from(via, ready)]
                        if via in self.hubs:
                            onward += self._through(via, destination_id, ready, 90, 4,
                                                    include_replacement)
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

    # -- the network map and Explore
    def network(self):
        """(stations, segments) for the map: [Station], [(line, network, a, b)]. Saved
        when the timetable is built; worked out (slowly, once) for an older timetable."""
        if getattr(self, "_segments", None) is None:
            try:
                self._segments = [tuple(r) for r in self.db.execute(
                    "SELECT line, network, a, b FROM segments ORDER BY line, a, b")]
            except sqlite3.OperationalError:            # built before the map existed
                self._segments = segments(self.db)
        return self.stations, self._segments

    REACH_MAX_MINUTES = 90

    def reach(self, origin_id, after, minutes=90):
        """How soon each train station can be reached from a train station, leaving at or
        after `after`: {station_id: arrival datetime} for those reached within `minutes`
        (the wait for the first train included). Trains and replacement buses only (no
        trams), with the same change times as journeys: 2 minutes, 5 between Metro and
        V/Line, none when the same train carries on under a new number, plus the walk
        between joined stations (Flinders Street and Town Hall).
        One pass over the trains leaving in the window, earliest first (a connection
        scan), so every station is worked out together in well under a second."""
        if after.tzinfo is None:
            raise ValueError("'after' must be timezone-aware")
        minutes = max(1, min(int(minutes), self.REACH_MAX_MINUTES))
        trains = [s.station_id for s in self._stations if s.mode == "train"]
        marks_st = ",".join("?" * len(trains))
        base = after.astimezone(timezone.utc)
        calls = {}
        local = after.astimezone(TZ)
        for service_date in (local.date() - timedelta(days=1), local.date()):
            services = self.services_on(service_date)
            if not services:
                continue
            start = service_day_start(service_date)
            shift = int((start - base).total_seconds())       # service seconds -> ours
            lo, hi = -shift, -shift + minutes * 60
            if hi < 0:
                continue
            marks = ",".join("?" * len(services))
            sql = ("SELECT st.trip_id, st.seq, st.station_id, st.arr, st.dep, t.block_id,"
                   " r.network FROM stop_times st"
                   " JOIN trips t ON t.trip_id = st.trip_id"
                   " JOIN routes r ON r.route_id = t.route_id"
                   f" WHERE st.station_id IN ({marks_st}) AND st.dep BETWEEN ? AND ?"  # nosec B608  # reviewed
                   f" AND t.service_id IN ({marks})")  # nosec B608  # reviewed
            for r in self.db.execute(sql, (*trains, max(lo, 0), hi, *services)):
                calls.setdefault((service_date, r["trip_id"]), []).append(
                    (r["seq"], r["station_id"], r["arr"] + shift, r["dep"] + shift,
                     r["block_id"], r["network"]))
        connections = []
        for (_, trip), stops in calls.items():
            stops.sort()
            for a, b in zip(stops, stops[1:]):
                if a[1] != b[1]:
                    connections.append((a[3], b[2], trip, a[1], b[1], a[4], a[5]))
        connections.sort()
        best = {origin_id: 0}            # station -> seconds after `after`
        came = {origin_id: None}         # station -> (trip, block, network, arrived)
        for near, secs in self._joined(origin_id):
            best[near], came[near] = secs, None
        boarded = set()
        stay = self.STAY_ON_SECONDS
        change = int(self.MIN_CHANGE.total_seconds())
        cross = int(self.MIN_CROSS_NETWORK_CHANGE.total_seconds())
        for dep, arr, trip, a, b, block, network in connections:
            if dep < 0:
                continue
            if trip not in boarded:
                if a not in best:
                    continue
                prev = came[a]
                if prev is None:
                    need = 0
                elif block and prev[1] == block and 0 <= dep - prev[3] <= stay:
                    need = 0                     # the same train, under a new number
                else:
                    need = change if prev[2] == network else cross
                if best[a] + need > dep:
                    continue
                boarded.add(trip)
            if arr < best.get(b, 1 << 30):
                best[b], came[b] = arr, (trip, block, network, arr)
                for near, secs in self._joined(b):
                    if arr + secs < best.get(near, 1 << 30):
                        best[near], came[near] = arr + secs, (None, "", network, arr + secs)
        limit = minutes * 60
        return {sid: (base + timedelta(seconds=secs)).astimezone(TZ)
                for sid, secs in best.items() if sid != origin_id and secs <= limit}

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
