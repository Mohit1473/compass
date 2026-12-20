"""Delay history: what the live feed said about every train, stop by stop.

The collector (python -m compass.collect) polls the Metro and V/Line feeds about once
a minute and stores each train's delay at each stop in data/history.db. Phase 2's
on-time odds are worked out from this table, so it has to be honest data:

* One row per train, service day and stop, updated as the train runs, so the row
  ends up holding the last thing the feed said about that stop.
* The scheduled time is stored beside the delay (predicted time minus delay), so a
  row can be checked against the timetable later.
* Trips are linked to the timetable the same way the planner does it (exact ID, or
  train number confirmed by times). Trips that can't be linked are still kept, with
  no timetable ID, and counted, never guessed.
* Cancellations and skipped stops are kept as such, not as huge delays.
"""
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone

from .config import TZ, data_dir
from .status import link_live

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    live_trip_id TEXT NOT NULL, service_date TEXT NOT NULL,
    trip_id TEXT,                      -- timetable trip ID, NULL if it couldn't be linked
    network TEXT NOT NULL, line TEXT, cancelled INTEGER NOT NULL DEFAULT 0,
    first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL,
    PRIMARY KEY (live_trip_id, service_date));
CREATE TABLE IF NOT EXISTS observations (
    live_trip_id TEXT NOT NULL, service_date TEXT NOT NULL, stop_id TEXT NOT NULL,
    station_id TEXT, seq INTEGER,
    scheduled INTEGER,                 -- unix time the timetable has for this stop
    delay INTEGER,                     -- seconds late (negative = early), NULL if skipped
    skipped INTEGER NOT NULL DEFAULT 0,
    observed_at INTEGER NOT NULL,      -- when the feed last said this
    PRIMARY KEY (live_trip_id, service_date, stop_id));
CREATE TABLE IF NOT EXISTS polls (
    polled_at INTEGER NOT NULL, network TEXT NOT NULL, trains INTEGER NOT NULL,
    linked INTEGER NOT NULL, error TEXT);
CREATE INDEX IF NOT EXISTS obs_station ON observations (station_id, scheduled);
CREATE INDEX IF NOT EXISTS trips_trip ON trips (trip_id);
"""

NETWORK_BY_PREFIX = {"01": "V/Line", "02": "Metro"}


def history_path():
    return data_dir() / "history.db"


def connect(path=None):
    db = sqlite3.connect(path or history_path())
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def _unix(when):
    return int(when.timestamp())


def _network(live_trip_id, timetable_network=None, feed_network=None):
    """The timetable's network if linked, else the feed's, else the ID's prefix
    ('02-...' or 'vic:02...')."""
    if timetable_network or feed_network:
        return timetable_network or feed_network
    code = (live_trip_id or "").removeprefix("vic:")[:2]
    return NETWORK_BY_PREFIX.get(code, "Unknown")


class Recorder:
    """Writes live trip updates into the history database."""

    def __init__(self, db, timetable):
        self.db = db
        self.tt = timetable
        self._station_of = {}
        self._route_of = {}

    def _station(self, stop_id):
        """The station of a platform stop, or the stop itself when the feed names the
        whole station ('vic:rail:WFY'), as it does for some extra trains."""
        if stop_id not in self._station_of:
            row = self.tt.db.execute("SELECT station_id FROM stops WHERE stop_id=?",
                                     (stop_id,)).fetchone()
            if row is None and self.tt.station(stop_id):
                self._station_of[stop_id] = stop_id
            else:
                self._station_of[stop_id] = row[0] if row else None
        return self._station_of[stop_id]

    def _route(self, trip_id):
        if trip_id not in self._route_of:
            row = self.tt.db.execute(
                "SELECT r.line, r.network FROM trips t JOIN routes r USING (route_id)"
                " WHERE t.trip_id=?", (trip_id,)).fetchone()
            self._route_of[trip_id] = (row["line"], row["network"]) if row else (None, None)
        return self._route_of[trip_id]

    def record(self, trips, now=None, network=None):
        """Store one poll's trips ({live_trip_id: TripStatus}) from one network's feed.
        Returns counts."""
        now = now or datetime.now(timezone.utc)
        stamp = _unix(now)
        linked, how = link_live(trips, self.tt, now.astimezone(TZ).date())
        static_of = {id(t): sid for sid, t in linked.items()}
        feed_network = network
        counts = Counter(trains=len(trips), linked=len(linked))
        for live_id, trip in trips.items():
            static_id = static_of.get(id(trip))
            line, network = self._route(static_id) if static_id else (None, None)
            network = _network(live_id, network, feed_network)
            service_date = trip.start_date or now.astimezone(TZ).strftime("%Y%m%d")
            self.db.execute(
                "INSERT INTO trips VALUES (?,?,?,?,?,?,?,?)"
                " ON CONFLICT (live_trip_id, service_date) DO UPDATE SET"
                " trip_id = COALESCE(excluded.trip_id, trip_id), line = COALESCE(excluded.line, line),"
                " cancelled = excluded.cancelled, last_seen = excluded.last_seen",
                (live_id, service_date, static_id, network, line, int(trip.cancelled),
                 stamp, stamp))
            for u in trip.updates:
                delay = u.departure_delay if u.departure_delay is not None else u.arrival_delay
                when = u.departure or u.arrival
                scheduled = _unix(when - timedelta(seconds=delay)) \
                    if when is not None and delay is not None else None
                if u.skipped:
                    delay = None
                self.db.execute(
                    "INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?)"
                    " ON CONFLICT (live_trip_id, service_date, stop_id) DO UPDATE SET"
                    " delay = excluded.delay, skipped = excluded.skipped,"
                    " scheduled = COALESCE(excluded.scheduled, scheduled),"
                    " seq = excluded.seq, observed_at = excluded.observed_at",
                    (live_id, service_date, u.stop_id, self._station(u.stop_id), u.sequence,
                     scheduled, delay, int(u.skipped), stamp))
                counts["stops"] += 1
        self.db.commit()
        return counts

    def log_poll(self, network, trains, linked, error=None, now=None):
        now = now or datetime.now(timezone.utc)
        self.db.execute("INSERT INTO polls VALUES (?,?,?,?,?)",
                        (_unix(now), network, trains, linked, error))
        self.db.commit()


def summary(db):
    """What the history holds, per network: days, trains, stop observations."""
    out = {}
    for r in db.execute(
            "SELECT t.network, COUNT(DISTINCT t.service_date) AS days,"
            " COUNT(*) AS trains, SUM(t.trip_id IS NOT NULL) AS linked,"
            " SUM(t.cancelled) AS cancelled, MIN(t.first_seen) AS first, MAX(t.last_seen) AS last"
            " FROM trips t GROUP BY t.network ORDER BY t.network"):
        stops = db.execute(
            "SELECT COUNT(*) FROM observations o JOIN trips t"
            " USING (live_trip_id, service_date) WHERE t.network=?", (r["network"],)).fetchone()[0]
        out[r["network"]] = {
            "days": r["days"], "trains": r["trains"], "linked": r["linked"] or 0,
            "cancelled": r["cancelled"] or 0, "stop_observations": stops,
            "first": datetime.fromtimestamp(r["first"], TZ), "last": datetime.fromtimestamp(r["last"], TZ)}
    return out


def main():
    """python -m compass.history: what has been collected so far."""
    path = history_path()
    if not path.exists():
        print("No history yet. Start the collector: python -m compass.collect")
        return 1
    with closing(connect(path)) as db:
        info = summary(db)
    if not info:
        print("The history database is empty so far.")
        return 1
    for network, s in info.items():
        print(f"{network}: {s['trains']:,} trains over {s['days']} service day(s),"
              f" {s['stop_observations']:,} stop observations")
        print(f"  linked to the timetable: {s['linked']:,} ({s['linked'] / s['trains']:.0%}),"
              f" cancelled: {s['cancelled']:,}")
        print(f"  from {s['first']:%a %d %b %H:%M} to {s['last']:%a %d %b %H:%M}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
