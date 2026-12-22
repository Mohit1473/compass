import io
import shutil
import tempfile
import unittest
import unittest.mock
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from google.transit import gtfs_realtime_pb2 as rt

from compass import live, probe
from compass.config import TZ
from compass.live import LiveError, LiveFeed
from compass.status import journey_status
from compass.timetable import Timetable, build
from tests.fixtures import build_zip

MON = date(2026, 12, 21)
KEY = "secret-key-123"


def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, 21, h, m, tzinfo=TZ)


def trip_updates(*trips, timestamp=None):
    """trips: (trip_id, [(stop_id, seq, delay_seconds, skipped)], cancelled)"""
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "2.0"
    msg.header.timestamp = int((timestamp or at("08:00")).timestamp())
    for trip_id, updates, cancelled in trips:
        e = msg.entity.add()
        e.id = trip_id
        e.trip_update.trip.trip_id = trip_id
        e.trip_update.trip.start_date = "20261221"
        if cancelled:
            e.trip_update.trip.schedule_relationship = rt.TripDescriptor.CANCELED
        for stop_id, seq, delay, skipped in updates:
            u = e.trip_update.stop_time_update.add()
            u.stop_id, u.stop_sequence = stop_id, seq
            if skipped:
                u.schedule_relationship = rt.TripUpdate.StopTimeUpdate.SKIPPED
            else:
                u.arrival.delay = delay
                u.departure.delay = delay
    return msg.SerializeToString()


def alerts(*items):
    msg = rt.FeedMessage()
    msg.header.gtfs_realtime_version = "2.0"
    msg.header.timestamp = int(at("08:00").timestamp())
    for alert_id, header, description, route_id, start, end in items:
        e = msg.entity.add()
        e.id = alert_id
        e.alert.effect = rt.Alert.SIGNIFICANT_DELAYS
        e.alert.header_text.translation.add(text=header, language="en")
        e.alert.description_text.translation.add(text=description, language="en")
        e.alert.informed_entity.add(route_id=route_id)
        p = e.alert.active_period.add()
        if start:
            p.start = int(start.timestamp())
        if end:
            p.end = int(end.timestamp())
    return msg.SerializeToString()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeFetch:
    def __init__(self, **payloads):
        self.payloads = payloads
        self.calls = []
        self.fail = None

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise self.fail
        return self.payloads[url.rsplit("/", 1)[1]]


class TestParsing(unittest.TestCase):
    def test_trip_updates(self):
        fetch = FakeFetch(**{"trip-updates": trip_updates(
            ("RED-WD-1", [("ALP1", 1, 120, False), ("CEN1", 3, 300, False)], False),
            ("RED-WD-2", [], True))})
        trips, when = LiveFeed(KEY, fetch).trip_updates()
        self.assertEqual(when, at("08:00"))
        self.assertEqual(trips["RED-WD-1"].delay_at({"ALP1", "ALP2"}), 120)
        self.assertTrue(trips["RED-WD-2"].cancelled)

    def test_delay_carries_forward_to_stops_without_their_own(self):
        fetch = FakeFetch(**{"trip-updates": trip_updates(
            ("RED-WD-1", [("ALP1", 1, 60, False)], False))})
        trips, _ = LiveFeed(KEY, fetch).trip_updates()
        self.assertEqual(trips["RED-WD-1"].delay_at({"CEN1", "CEN2"}, stop_sequence=3), 60)
        self.assertIsNone(trips["RED-WD-1"].delay_at({"CEN1"}))   # no sequence: unknown

    def test_skipped_stop(self):
        fetch = FakeFetch(**{"trip-updates": trip_updates(
            ("RED-WD-1", [("BRA1", 2, 0, True)], False))})
        trips, _ = LiveFeed(KEY, fetch).trip_updates()
        self.assertTrue(trips["RED-WD-1"].skips({"BRA1", "BRA2"}))
        self.assertIsNone(trips["RED-WD-1"].delay_at({"BRA1"}))

    def test_alerts_are_cleaned_and_capped(self):
        nasty = "Delays\x00\x07 on Red line. " + "x" * 2000
        fetch = FakeFetch(**{"service-alerts": alerts(
            ("A1", "Red line delays", nasty, "R:RED:", at("07:00"), at("09:00")))})
        [a], _ = LiveFeed(KEY, fetch).alerts()
        self.assertEqual(a.effect, "SIGNIFICANT_DELAYS")
        self.assertEqual(a.route_ids, ["R:RED:"])
        self.assertNotIn("\x00", a.description)
        self.assertLessEqual(len(a.description), live.MAX_ALERT_TEXT)
        self.assertTrue(a.active_at(at("08:00")))
        self.assertFalse(a.active_at(at("10:00")))


class TestCachingAndLimits(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.fetch = FakeFetch(**{"trip-updates": trip_updates(("RED-WD-1", [], False))})
        self.feed = LiveFeed(KEY, self.fetch, clock=self.clock)

    def test_cached_for_30_seconds(self):
        self.feed.trip_updates()
        self.clock.t += 29
        self.feed.trip_updates()
        self.assertEqual(len(self.fetch.calls), 1)
        self.clock.t += 2
        self.feed.trip_updates()
        self.assertEqual(len(self.fetch.calls), 2)

    def test_stays_under_the_rate_limit(self):
        with mock.patch.object(live, "CACHE_SECONDS", 0):       # no cache: hammer the feed
            for _ in range(live.MAX_CALLS_PER_MINUTE + 10):
                self.feed.trip_updates()
                self.clock.t += 1
            self.assertEqual(len(self.fetch.calls), live.MAX_CALLS_PER_MINUTE)
            self.clock.t += 60                                    # a minute later: allowed again
            self.feed.trip_updates()
            self.assertEqual(len(self.fetch.calls), live.MAX_CALLS_PER_MINUTE + 1)

    def test_serves_the_last_good_copy_when_the_feed_fails(self):
        first, _ = self.feed.trip_updates()
        self.clock.t += 60
        self.fetch.fail = LiveError("couldn't reach the live feed (URLError)")
        again, _ = self.feed.trip_updates()
        self.assertIs(again, first)

    def test_fails_clearly_with_nothing_cached(self):
        self.fetch.fail = LiveError("live feed returned HTTP 401: the key was refused")
        with self.assertRaises(LiveError):
            self.feed.trip_updates()

    def test_garbage_response(self):
        feed = LiveFeed(KEY, FakeFetch(**{"trip-updates": b"<html>not protobuf"}))
        with self.assertRaises(LiveError):
            feed.trip_updates()

    def test_needs_a_key(self):
        with self.assertRaises(LiveError) as ctx:
            LiveFeed("")
        self.assertIn("TRANSPORT_VIC_API_KEY", str(ctx.exception))

    def test_http_errors_never_include_the_key(self):
        import urllib.error
        feed = LiveFeed(KEY)
        err = urllib.error.HTTPError("https://example.invalid", 401, "Unauthorized", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(LiveError) as ctx:
                feed.trip_updates()
        self.assertNotIn(KEY, str(ctx.exception))
        self.assertIn("401", str(ctx.exception))

    def test_requests_send_the_key_in_the_keyid_header(self):
        feed = LiveFeed(KEY)
        seen = {}

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout):
            seen.update(req.header_items())
            seen["url"] = req.full_url
            return Resp(trip_updates())
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            feed.trip_updates()
        self.assertEqual(seen.get("Keyid"), KEY)
        self.assertTrue(seen["url"].endswith("/metro/trip-updates"))


class TestJourneyStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        build(build_zip(cls.tmp / "gtfs.zip"), cls.tmp / "t.db")
        cls.tt = Timetable(cls.tmp / "t.db")

    @classmethod
    def tearDownClass(cls):
        cls.tt.db.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def journey(self, origin, dest, hhmm):
        o = self.tt.find_station(origin)[0][0].station_id
        d = self.tt.find_station(dest)[0][0].station_id
        return self.tt.journeys(o, d, at(hhmm))[0]

    def test_late_train_shifts_expected_times(self):
        j = self.journey("Alpha", "Central", "07:55")
        trips, _ = LiveFeed(KEY, FakeFetch(**{"trip-updates": trip_updates(
            (j.trip_id, [("ALP1", 1, 180, False), ("CEN1", 3, 240, False)], False))})
        ).trip_updates()
        s = journey_status(j, trips, self.tt)
        leg = s["legs"][0]
        self.assertEqual((leg.departure_delay, leg.arrival_delay), (180, 240))
        self.assertEqual(s["expected_arrival"], j.arrives + timedelta(minutes=4))
        self.assertTrue(s["works"])

    def test_cancelled_train_breaks_the_journey(self):
        j = self.journey("Alpha", "Central", "07:55")
        trips, _ = LiveFeed(KEY, FakeFetch(**{"trip-updates": trip_updates(
            (j.trip_id, [], True))})).trip_updates()
        self.assertFalse(journey_status(j, trips, self.tt)["works"])

    def test_a_late_first_train_can_miss_the_connection(self):
        j = self.journey("Alpha", "Delta", "07:55")          # Red 08:00 -> Central 08:20, Blue 08:25
        self.assertEqual(j.changes, 1)
        trips, _ = LiveFeed(KEY, FakeFetch(**{"trip-updates": trip_updates(
            (j.legs[0].trip_id, [("CEN1", 3, 300, False)], False))})).trip_updates()
        s = journey_status(j, trips, self.tt)
        self.assertFalse(s["connections_ok"])
        self.assertFalse(s["works"])

    def test_unknown_trip_is_reported_as_unknown(self):
        j = self.journey("Alpha", "Central", "07:55")
        s = journey_status(j, {}, self.tt)
        self.assertFalse(s["legs"][0].known)
        self.assertTrue(s["works"])


class TestProbe(unittest.TestCase):
    def test_without_a_key_explains_what_to_do(self):
        out = io.StringIO()
        with mock.patch.dict("os.environ", {"TRANSPORT_VIC_API_KEY": ""}), \
                mock.patch.object(probe, "load_env"), redirect_stdout(out):
            self.assertEqual(probe.main(), 1)
        self.assertIn("No TRANSPORT_VIC_API_KEY", out.getvalue())


class ErrorDetailTests(unittest.TestCase):
    def test_http_400_shows_server_message_without_key(self):
        import io, urllib.error
        from compass import live
        key = "SECRETKEY123"
        body = io.BytesIO(b"<html><b>Invalid key SECRETKEY123</b></html>")
        err = urllib.error.HTTPError("http://x", 400, "Bad Request", {}, body)
        feed = live.LiveFeed(key)
        with unittest.mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(live.LiveError) as ctx:
                feed._http("http://x")
        msg = str(ctx.exception)
        self.assertIn("HTTP 400", msg)
        self.assertIn("Invalid key [key]", msg)
        self.assertNotIn(key, msg)

    def test_sends_user_agent(self):
        import urllib.request
        from compass import live
        seen = {}
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b""
        def fake(req, timeout):
            seen.update({k.lower(): v for k, v in req.header_items()})
            return Resp()
        with unittest.mock.patch("urllib.request.urlopen", side_effect=fake):
            live.LiveFeed("K")._http("http://x")
        self.assertTrue(seen["user-agent"].startswith("Compass/"))
        self.assertEqual(seen["keyid"], "K")

    def test_cloudflare_1010_explained(self):
        import io, urllib.error
        from compass import live
        err = urllib.error.HTTPError("http://x", 403, "Forbidden", {}, io.BytesIO(b"error code: 1010"))
        with unittest.mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(live.LiveError) as ctx:
                live.LiveFeed("K")._http("http://x")
        self.assertIn("Cloudflare 1010", str(ctx.exception))

    def test_describe_key_never_shows_it(self):
        from compass.probe import describe_key
        text = describe_key("abc-123")
        self.assertNotIn("abc-123", text)
        self.assertIn("7 characters", text)
        self.assertIn("Warning", describe_key("Key: abc"))


if __name__ == "__main__":
    unittest.main()


class NetworkFeedTests(unittest.TestCase):
    def test_vline_uses_its_own_path_and_label(self):
        urls = []
        def fetch(url):
            urls.append(url)
            return trip_updates(("01-GEL--1-T2-8001", [("S1", 1, 60, False)], False))
        trips, _ = LiveFeed(KEY, fetch, network="V/Line").trip_updates()
        self.assertTrue(urls[0].endswith("/vline/trip-updates"))
        self.assertIn("01-GEL--1-T2-8001", trips)

    def test_unknown_network_refused(self):
        with self.assertRaises(ValueError):
            LiveFeed(KEY, network="Bus")

    def test_both_networks_merged_and_one_failure_reported(self):
        from compass.live import LiveNetworks
        def fetch(url):
            if "/vline/" in url:
                raise LiveError("V/Line live feed returned HTTP 503")
            return trip_updates(("02-FKN--1-T2-1000", [("S1", 1, 0, False)], False))
        both = LiveNetworks(KEY, fetch=fetch)
        trips, _, errors = both.trip_updates()
        self.assertEqual(list(trips), ["02-FKN--1-T2-1000"])
        self.assertIn("V/Line", errors)

    def test_all_networks_failing_raises(self):
        from compass.live import LiveNetworks
        def fetch(url):
            raise LiveError("down")
        with self.assertRaises(LiveError):
            LiveNetworks(KEY, fetch=fetch).trip_updates()

    def test_vline_alerts_not_requested(self):
        calls = []
        feed = LiveFeed(KEY, lambda url: calls.append(url), network="V/Line")
        self.assertEqual(feed.alerts(), ([], None))
        self.assertEqual(calls, [])

    def test_alerts_tagged_with_network(self):
        from compass.live import LiveNetworks
        def fetch(url):
            if url.endswith("service-alerts"):
                return alerts(("A1", "Minor delays", "Signal fault", "R", None, None))
            return trip_updates()
        urls = []
        def logged(url):
            urls.append(url)
            return fetch(url)
        found, _, _ = LiveNetworks(KEY, fetch=logged).alerts()
        self.assertEqual([a.network for a in found], ["Metro", "Tram"])   # V/Line has none
        self.assertFalse(any("/vline/" in u for u in urls))   # V/Line has no alerts feed
