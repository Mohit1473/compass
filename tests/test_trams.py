"""Trams: the build (stop pairs, repeated days stored once, past days skipped, walking
links), trips that mix trams and trains, live tram data, and the tools' wording."""
import shutil
import sqlite3
import tempfile
import unittest
import unittest.mock
from datetime import date, datetime, timezone
from pathlib import Path

from compass.agent.tools import Tools
from compass.config import TZ
from compass.live import StopUpdate, TripStatus
from compass.status import link_live
from compass.timetable import Timetable, build, runs_between, tram_stop_name
from tests.fixtures import build_tram_zip, build_vline_zip, build_zip

TMP = TT = SUMMARY = None
MON = date(2026, 12, 21)


def setUpModule():
    global TMP, TT, SUMMARY
    TMP = Path(tempfile.mkdtemp())
    SUMMARY = build([build_zip(TMP / "m.zip"), build_vline_zip(TMP / "v.zip"),
                     build_tram_zip(TMP / "t.zip")], TMP / "tt.db", since=date(2026, 12, 15))
    TT = Timetable(TMP / "tt.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


def at(hhmm, day=MON):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def place(name):
    return TT.find_station(name)[0][0]


def rows(sql, *args):
    return [tuple(r) for r in TT.db.execute(sql, args).fetchall()]


class TestBuild(unittest.TestCase):
    def test_tram_network_and_stop_pairs(self):
        self.assertEqual(SUMMARY["networks"], "Metro, V/Line, Tram")
        uni = place("Uni/Main St #5")
        self.assertEqual((uni.mode, uni.station_id), ("tram", "tram:uni-main-st-5"))
        # Both sides of the road are one place.
        self.assertEqual(sorted(TT.stop_ids(uni.station_id)), ["T5a", "T5b"])
        self.assertEqual(place("Central").mode, "train")

    def test_repeated_days_stored_once(self):
        self.assertEqual(rows("SELECT service_id, same_as FROM service_alias"),
                         [("03:D2", "03:D1")])
        stored = {r[0] for r in rows("SELECT trip_id FROM trips WHERE trip_id LIKE '03-%'")}
        self.assertEqual(stored, {"03-1--1-D1-0", "03-1--1-D1-1", "03-1--1-D4-0",
                                  "03-1--1-D4-1"})            # D2 repeats D1; D3 is past
        tuesday = TT.services_on(date(2026, 12, 22))
        self.assertIn("03:D1", tuesday)                       # Tuesday uses Monday's copy
        self.assertNotIn("03:D2", tuesday)

    def test_routes_named_and_hubs_are_train_stations(self):
        self.assertIn("Route 1", TT.lines())
        modes = {TT.station_mode(h) for h in TT.hubs}
        self.assertLessEqual(modes, {"train"})

    def test_walks_link_tram_stops_and_stations(self):
        stop = place("Central Station/Main St #1").station_id
        secs = TT.walk_seconds(stop, place("Central").station_id)
        self.assertIsNotNone(secs)
        self.assertGreater(secs, 60)
        self.assertLess(secs, 6 * 60)
        self.assertIsNone(TT.walk_seconds(stop, place("Uni/Main St #5").station_id))


class TestSearch(unittest.TestCase):
    def test_street_names_in_any_order(self):
        self.assertEqual(place("Main St/Central Station").name, "Central Station/Main St #1")
        self.assertEqual(place("Side and Main").name, "Main St/Side St #3")

    def test_train_station_still_wins_its_own_name(self):
        self.assertEqual(place("Central").name, "Central")


class TestJourneys(unittest.TestCase):
    def test_tram_then_walk_then_train(self):
        js = TT.journeys(place("Uni/Main St #5").station_id, place("Delta").station_id,
                         at("07:55"), max_changes=1)
        j = js[0]
        self.assertEqual([leg.line for leg in j.legs], ["Route 1", "Blue"])
        self.assertEqual(j.legs[0].to_station, "Central Station/Main St #1")
        self.assertEqual(j.legs[1].from_station, "Central")
        self.assertEqual((j.changes, j.stays_on), (1, [False]))   # a walk is never "stay on"

    def test_walk_at_the_end(self):
        j = TT.journeys(place("Uni/Main St #5").station_id, place("Central").station_id,
                        at("07:55"))[0]
        self.assertEqual(j.legs[0].line, "Route 1")
        self.assertIsNotNone(j.walk_after)
        self.assertGreater(j.arrives, j.legs[-1].arrives)         # the walk takes time

    def test_repeated_day_has_trams(self):
        tuesday = datetime(2026, 12, 22, 7, 55, tzinfo=TZ)
        js = TT.journeys(place("Uni/Main St #5").station_id,
                         place("Central Station/Main St #1").station_id, tuesday)
        self.assertEqual(js[0].legs[0].trip_id, "03-1--1-D1-0")


class TestLive(unittest.TestCase):
    def test_a_repeated_days_trip_matches_its_stored_copy(self):
        self.assertEqual(TT.match_live_trip("03-1--1-D2-0", date(2026, 12, 22)),
                         ("03-1--1-D1-0", "repeat"))

    def test_tram_delays_worked_out_from_predicted_times(self):
        predicted = datetime(2026, 12, 22, 8, 7, tzinfo=TZ).astimezone(timezone.utc)
        trip = TripStatus("03-1--1-D2-0", "aus:vic:vic-03-1:", "20261222", False, [
            StopUpdate("T3a", 2, None, None, predicted, predicted)])
        linked, counts = link_live({"03-1--1-D2-0": trip}, TT)
        self.assertEqual(counts["repeat"], 1)
        live = linked["03-1--1-D1-0"]
        self.assertEqual(live.delay_at(["T3a"], 2), 120)         # 08:07 against 08:05


class TestTools(unittest.TestCase):
    def tools(self):
        return Tools(TT, None, None, now=lambda: at("07:55"))

    def test_trip_says_where_to_walk(self):
        r = self.tools().call("plan_trip", {"origin": "Uni/Main St #5", "destination": "Delta",
                                            "leave_after": "07:55"})
        first = r["options"][0]
        self.assertEqual(first["legs"][0]["mode"], "tram")
        change = first["legs"][1]["change_here"]
        self.assertIn("walk about", change)
        self.assertIn("Central Station/Main St #1", change)

    def test_route_numbers_understood(self):
        for said in ("1", "route 1", "Route 1", "tram 1"):
            r = self.tools().call("next_departures", {"station": "Uni/Main St #5", "line": said})
            self.assertEqual(r.get("line"), "Route 1", said)
            self.assertEqual(r["departures"][0]["departs"], "08:00")


if __name__ == "__main__":
    unittest.main()


class NewerFeeds(unittest.TestCase):
    """PTV's newer releases: number-first parent stop names, and months of timetable."""

    def test_number_first_names_are_rewritten(self):
        self.assertEqual(tram_stop_name("11-Collins St/Swanston St"), "Collins St/Swanston St #11")
        self.assertEqual(tram_stop_name("D14-Southern Cross Station/Collins St"),
                         "Southern Cross Station/Collins St #D14")
        self.assertEqual(tram_stop_name("130a-Raglan St/Clarendon St"),
                         "Raglan St/Clarendon St #130a")
        self.assertEqual(tram_stop_name("Glenferrie Rd/Wattletree Rd #45"),
                         "Glenferrie Rd/Wattletree Rd #45")

    def test_runs_between(self):
        weekends = {"monday": "0", "tuesday": "0", "wednesday": "0", "thursday": "0",
                    "friday": "0", "saturday": "1", "sunday": "1",
                    "start_date": "20270102", "end_date": "20270125"}
        self.assertTrue(runs_between(weekends, (), "20261221", "20270131"))
        self.assertFalse(runs_between(weekends, (), "20261221", "20270101"))   # starts later
        self.assertFalse(runs_between(weekends, (), "20270104", "20270108"))   # Mon to Fri
        self.assertTrue(runs_between(weekends, (), "20270104", "20270109"))    # reaches Sat
        self.assertTrue(runs_between(None, ("20261225",), "20261221", "20261231"))
        self.assertFalse(runs_between(None, ("20270225",), "20261221", "20261231"))

    def test_parent_stops_and_the_horizon(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            summary = build([build_tram_zip(tmp / "t.zip", parents=True)], tmp / "tt.db",
                            since=date(2026, 12, 15), until=date(2026, 12, 22))
            self.assertEqual(summary["valid_to"], "20261222")
            tt = Timetable(tmp / "tt.db")
            try:
                uni = tt.find_station("Uni/Main St")[0][0]
                self.assertEqual((uni.station_id, uni.name), ("P5", "Uni/Main St #5"))
                services = {r[0] for r in tt.db.execute("SELECT service_id FROM services")}
                self.assertEqual(services, {"D1", "D2"})     # 14 Dec past, 23 Dec too far
            finally:
                tt.db.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TramColour(unittest.TestCase):
    def test_every_tram_route_is_tram_green(self):
        from compass.web import TRAM_GREEN, line_colours
        colours = line_colours(TT)
        self.assertEqual(colours["Route 1"], TRAM_GREEN)       # the feed says B5BD00
        trains = {k: v for k, v in colours.items() if not k.startswith("Route ")}
        self.assertTrue(trains)
        self.assertNotIn(TRAM_GREEN, trains.values())          # trains keep their own


class Streets(unittest.TestCase):
    """A bare street name ("Main Street") uses a tram stop on it, chosen without
    extra searches, and says which."""

    def setUp(self):
        import compass.timetable as timetable
        patcher = unittest.mock.patch.object(timetable, "STREET_GAP_METRES", 5000)
        patcher.start()                          # the fixture's stops are 2 km apart
        self.addCleanup(patcher.stop)

    def test_street_key(self):
        from compass.timetable import street_key
        self.assertEqual(street_key("Collins Street"), "collins st")
        self.assertEqual(street_key("St Kilda Road"), "st kilda rd")
        self.assertIsNone(street_key("Box Hill"))
        self.assertIsNone(street_key("Street"))

    def test_stops_in_order_along_the_street(self):
        stops, elsewhere = TT.street_stops("Main Street")
        names = [s.name for s in stops]
        self.assertEqual(sorted(names), sorted(["Uni/Main St #5", "Main St/Side St #3",
                                                "Central Station/Main St #1"]))
        self.assertEqual(names[1], "Main St/Side St #3")       # the middle one is between
        self.assertEqual(elsewhere, 0)

    def test_trip_from_a_station_uses_the_stop_a_walk_from_a_station(self):
        tools = Tools(TT, now=lambda: at("07:00"))
        result = tools.plan_trip("Alpha", "Main Street", leave_after="07:30")
        self.assertEqual(result["to"], "Central Station/Main St #1")
        note = result["station_notes"][0]
        self.assertIn("Main Street has 3 tram stops", note)
        self.assertIn("Using Central Station/Main St #1, the nearest to Alpha", note)

    def test_departures_from_a_street(self):
        tools = Tools(TT, now=lambda: at("07:50"))
        result = tools.next_departures("Main Street")
        self.assertIn(result["station"], {s.name for s in TT.street_stops("Main Street")[0]})
        self.assertIn("Main Street has 3 tram stops", result["station_notes"][0])

    def test_a_station_name_is_not_a_street(self):
        self.assertIsNone(Tools(TT)._street("Central"))


class Spelling(unittest.TestCase):
    def test_sounds_alike(self):
        from compass.timetable import _sounds
        self.assertEqual(_sounds("glenfery"), _sounds("Glenferrie"))
        self.assertEqual(_sounds("Rockbank"), _sounds("rokbank"))
        self.assertNotEqual(_sounds("Glenroy"), _sounds("Glenferrie"))


class SearchBox(unittest.TestCase):
    """Suggestions for the From and To boxes include tram stops, trains first."""

    def test_trains_before_tram_stops(self):
        found = [s.name for s, _ in TT.suggest("central")]
        self.assertEqual(found[0], "Central")
        self.assertIn("Central Station/Main St #1", found)

    def test_a_street_finds_its_stops(self):
        found = [s.name for s, _ in TT.suggest("main st")]
        self.assertEqual(set(found), {"Central Station/Main St #1", "Main St/Side St #3",
                                      "Uni/Main St #5"})
        self.assertEqual(found[0], "Main St/Side St #3")       # starts with it

    def test_web_names_drop_the_stop_number(self):
        from compass.agent.tools import Tools
        from compass.web import App
        app = App(Tools(TT, None, None), None)
        names = [p["name"] for p in app.places("v", "uni").body["places"]]
        self.assertEqual(names, ["Uni/Main St"])


class WalkToStation(unittest.TestCase):
    """A trip ending at a tram stop also tries the nearest station within a walk, even
    when two tram stops are nearer (RMIT: walk from Melbourne Central, no tram)."""

    def test_nearest_station_added_after_the_two_nearest(self):
        from unittest import mock
        stop, uni, side = (place(n).station_id for n in ("Central Station/Main St",
                                                         "Uni/Main St", "Main St/Side St"))
        central = place("Central").station_id
        walks = [(uni, 60), (side, 90), (central, 200)]
        with mock.patch.object(Timetable, "walks", return_value=walks):
            self.assertEqual(TT._end_walks(stop), walks)
        with mock.patch.object(Timetable, "walks", return_value=walks[:2]):
            self.assertEqual(TT._end_walks(stop), walks[:2])     # no station: as before
