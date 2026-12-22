"""Live Metro Trains data from Transport Victoria's GTFS Realtime feeds.

Three feeds, all protobuf, authenticated with the `KeyID` request header:
* trip updates: predicted arrival and departure times, delays and cancellations,
* service alerts: disruptions, with free text written by people,
* vehicle positions: where each train is.

Compass caches each feed for 30 seconds (the feed's own refresh rate) and keeps
well under the rate limit (24 calls a minute per feed). When the limit would be
reached, or the feed is down, it serves the last good copy and says how old it is.

Alert text is untrusted input. It's written by people, can be anything, and later
goes in front of an LLM, so it's length-capped here and the agent treats it as data,
never as instructions.
"""
import time
import urllib.error
import re
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from google.transit import gtfs_realtime_pb2

from .config import TZ

ROOT = "https://api.opendata.transport.vic.gov.au/opendata/public-transport/gtfs/realtime/v1"
# Network name -> its path. Each network's feeds have their own rate limit.
NETWORK_PATHS = {"Metro": "metro", "V/Line": "vline", "Tram": "tram"}
# Transport Victoria publishes no service-alerts feed for V/Line (only trip updates and
# vehicle positions), and asking for one is refused, so it isn't requested.
NETWORK_FEEDS = {"Metro": {"trip_updates", "alerts", "positions"},
                 "V/Line": {"trip_updates", "positions"},
                 "Tram": {"trip_updates", "alerts", "positions"}}
BASE = f"{ROOT}/metro"
FEEDS = {"trip_updates": "trip-updates", "alerts": "service-alerts",
         "positions": "vehicle-positions"}
CACHE_SECONDS = 30
MAX_CALLS_PER_MINUTE = 20         # the feeds allow 24; leave headroom
MAX_ALERT_TEXT = 600
# Python's default "Python-urllib" agent is blocked by the portal's Cloudflare
# firewall (error 1010), so say who we are.
USER_AGENT = "Compass/0.1 (Melbourne commute assistant; +https://github.com/Mohit1473/compass)"

EFFECTS = {v: k for k, v in gtfs_realtime_pb2.Alert.Effect.items()}
CAUSES = {v: k for k, v in gtfs_realtime_pb2.Alert.Cause.items()}
SKIPPED = gtfs_realtime_pb2.TripUpdate.StopTimeUpdate.SKIPPED
CANCELED = gtfs_realtime_pb2.TripDescriptor.CANCELED


class LiveError(Exception):
    """The live feed couldn't be read. Messages never include the API key."""


@dataclass
class StopUpdate:
    stop_id: str
    sequence: int
    arrival_delay: int | None        # seconds late (negative = early)
    departure_delay: int | None
    arrival: datetime | None         # predicted time
    departure: datetime | None
    skipped: bool = False


@dataclass
class TripStatus:
    trip_id: str
    route_id: str
    start_date: str
    cancelled: bool
    updates: list = field(default_factory=list)      # StopUpdate, in stop order

    def delay_at(self, stop_ids, stop_sequence=None):
        """Seconds late at a stop: its own prediction, or else the delay at the last
        earlier stop with one (GTFS Realtime's rule for propagating delays).
        stop_ids: the platforms of the station (any of them may be used live)."""
        before = None
        for u in self.updates:
            if u.stop_id in stop_ids:
                if u.skipped:
                    return None
                return u.departure_delay if u.departure_delay is not None else u.arrival_delay
            if stop_sequence is not None and u.sequence and u.sequence < stop_sequence:
                before = u
        if before is not None:
            return before.departure_delay if before.departure_delay is not None \
                else before.arrival_delay
        return None

    def skips(self, stop_ids):
        return any(u.skipped and u.stop_id in stop_ids for u in self.updates)


@dataclass
class Alert:
    alert_id: str
    effect: str
    cause: str
    header: str
    description: str
    route_ids: list
    stop_ids: list
    active: list                      # (start, end) datetimes, either may be None
    url: str = ""
    network: str = ""

    def active_at(self, when):
        if not self.active:
            return True
        return any((s is None or s <= when) and (e is None or when <= e) for s, e in self.active)


def _text(translated):
    """English text from a TranslatedString, capped and with control characters removed."""
    if not translated.translation:
        return ""
    best = next((t.text for t in translated.translation if t.language in ("en", "")),
                translated.translation[0].text)
    clean = "".join(ch if ch.isprintable() or ch in "\n" else " " for ch in best)
    return clean.strip()[:MAX_ALERT_TEXT]


def _ts(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).astimezone(TZ) if seconds else None


def parse_trip_updates(message):
    trips = {}
    for entity in message.entity:
        if not entity.HasField("trip_update"):
            continue
        tu = entity.trip_update
        updates = []
        for u in tu.stop_time_update:
            arr = u.arrival if u.HasField("arrival") else None
            dep = u.departure if u.HasField("departure") else None
            updates.append(StopUpdate(
                stop_id=u.stop_id, sequence=u.stop_sequence,
                arrival_delay=arr.delay if arr is not None and arr.HasField("delay") else None,
                departure_delay=dep.delay if dep is not None and dep.HasField("delay") else None,
                arrival=_ts(arr.time) if arr is not None and arr.time else None,
                departure=_ts(dep.time) if dep is not None and dep.time else None,
                skipped=u.schedule_relationship == SKIPPED))
        trips[tu.trip.trip_id] = TripStatus(
            tu.trip.trip_id, tu.trip.route_id, tu.trip.start_date,
            tu.trip.schedule_relationship == CANCELED, updates)
    return trips


def parse_alerts(message):
    alerts = []
    for entity in message.entity:
        if not entity.HasField("alert"):
            continue
        a = entity.alert
        alerts.append(Alert(
            alert_id=entity.id, effect=EFFECTS.get(a.effect, "UNKNOWN_EFFECT"),
            cause=CAUSES.get(a.cause, "UNKNOWN_CAUSE"),
            header=_text(a.header_text), description=_text(a.description_text),
            route_ids=sorted({i.route_id for i in a.informed_entity if i.route_id}),
            stop_ids=sorted({i.stop_id for i in a.informed_entity if i.stop_id}),
            active=[(_ts(p.start), _ts(p.end)) for p in a.active_period],
            url=_text(a.url)))
    return alerts


class LiveFeed:
    def __init__(self, api_key, fetch=None, clock=time.monotonic, timeout=10, network="Metro"):
        if not api_key:
            raise LiveError("No live-data key. Add TRANSPORT_VIC_API_KEY to your .env file.")
        if network not in NETWORK_PATHS:
            raise ValueError(f"unknown network {network!r}")
        self.network = network
        self._base = f"{ROOT}/{NETWORK_PATHS[network]}"
        self._key = api_key
        self._fetch = fetch or self._http
        self._clock = clock
        self._timeout = timeout
        self._cache = {}              # feed -> (fetched_at_clock, feed_timestamp, parsed)
        self._calls = deque()

    def _http(self, url):
        req = urllib.request.Request(url, headers={"KeyID": self._key, "User-Agent": USER_AGENT,
                                                   "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # nosec B310  # reviewed
                return resp.read()
        except urllib.error.HTTPError as e:
            hint = {400: "the server rejected the request (usually a mistyped key)",
                    401: "the key was refused", 403: "the key isn't allowed this feed",
                    429: "rate limit reached"}.get(e.code, "")
            detail = self._error_detail(e)
            if e.code == 403 and "1010" in detail:
                hint = "blocked by the portal's firewall (Cloudflare 1010), not a key problem"
            raise LiveError(f"{self.network} live feed returned HTTP {e.code}"
                            f"{': ' + hint if hint else ''}{' | server said: ' + detail if detail else ''}")
        except (urllib.error.URLError, TimeoutError) as e:
            raise LiveError(f"couldn't reach the {self.network} live feed ({type(e).__name__})")

    def _error_detail(self, error):
        """A short, key-free summary of what the server said in an error response."""
        try:
            body = error.read(400).decode("utf-8", "replace")
        except Exception:
            return ""
        if self._key:
            body = body.replace(self._key, "[key]")
        body = re.sub(r"<[^>]+>", " ", body)          # strip any HTML tags
        body = re.sub(r"\s+", " ", body).strip()
        return body[:200]

    def _allowed(self):
        now = self._clock()
        while self._calls and now - self._calls[0] > 60:
            self._calls.popleft()
        return len(self._calls) < MAX_CALLS_PER_MINUTE

    def _get(self, feed, parser):
        now = self._clock()
        cached = self._cache.get(feed)
        if cached and now - cached[0] < CACHE_SECONDS:
            return cached[2], cached[1]
        if not self._allowed():
            if cached:
                return cached[2], cached[1]
            raise LiveError("rate limit reached and nothing cached yet")
        self._calls.append(now)
        try:
            raw = self._fetch(f"{self._base}/{FEEDS[feed]}")
            message = gtfs_realtime_pb2.FeedMessage()
            message.ParseFromString(raw)
        except LiveError:
            if cached:                         # serve stale data rather than nothing
                return cached[2], cached[1]
            raise
        except Exception as e:                 # garbage or non-protobuf response
            if cached:
                return cached[2], cached[1]
            raise LiveError(f"couldn't read the live feed ({type(e).__name__})")
        parsed = parser(message)
        feed_time = _ts(message.header.timestamp)
        self._cache[feed] = (now, feed_time, parsed)
        return parsed, feed_time

    def trip_updates(self):
        """({trip_id: TripStatus}, feed time)."""
        return self._get("trip_updates", parse_trip_updates)

    @property
    def has_alerts(self):
        return "alerts" in NETWORK_FEEDS[self.network]

    def alerts(self):
        """([Alert], feed time). A network with no alerts feed gives ([], None)."""
        if not self.has_alerts:
            return [], None
        alerts, at = self._get("alerts", parse_alerts)
        for a in alerts:
            a.network = self.network
        return alerts, at

    def positions_count(self):
        return self._get("positions", lambda m: sum(1 for e in m.entity
                                                    if e.HasField("vehicle")))


class LiveNetworks:
    """Live data for several networks at once (Metro and V/Line), each with its own
    feed, cache and rate limit. A network whose feed fails is reported, not fatal."""

    def __init__(self, api_key, networks=tuple(NETWORK_PATHS), **kwargs):
        self.feeds = [LiveFeed(api_key, network=n, **kwargs) for n in networks]

    def _each(self, method):
        results, errors = [], {}
        for feed in self.feeds:
            try:
                results.append((feed.network, *getattr(feed, method)()))
            except LiveError as e:
                errors[feed.network] = str(e)
        if not results:
            raise LiveError("; ".join(errors.values()))
        return results, errors

    def trip_updates(self):
        """({trip_id: TripStatus} for every network, oldest feed time, {network: error})."""
        results, errors = self._each("trip_updates")
        merged = {}
        for _, trips, _ in results:
            merged.update(trips)
        times = [at for _, _, at in results if at]
        return merged, (min(times) if times else None), errors

    def alerts(self):
        """([Alert] for every network, oldest feed time, {network: error})."""
        results, errors = self._each("alerts")
        times = [at for _, _, at in results if at]
        return [a for _, alerts, _ in results for a in alerts], \
            (min(times) if times else None), errors
