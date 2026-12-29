"""The network map, Explore and Day out: the map's stretches of line, the search for
every station you can reach, OpenStreetMap places and their opening hours, and the
web endpoints. The timetable is the small test one (see fixtures)."""
import shutil
import tempfile
import unittest
import urllib.error
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from compass import pois
from compass.agent.tools import Tools
from compass.config import TZ
from compass.timetable import Timetable, build
from compass.web import App, line_colours, neighbours_only
from tests.fixtures import build_vline_zip, build_zip

TMP = TT = None
NOW = datetime(2026, 12, 21, 7, 55, tzinfo=TZ)          # a Monday


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build([build_zip(TMP / "m.zip"), build_vline_zip(TMP / "v.zip")], TMP / "tt.db")
    TT = Timetable(TMP / "tt.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


def at(hh, mm, day=21):
    return datetime(2026, 12, day, hh, mm, tzinfo=TZ)


def minutes(found, start):
    return {TT.station(k).name: round((v - start).total_seconds() / 60) for k, v in found.items()}


class TestSegments(unittest.TestCase):
    def test_built_with_the_timetable(self):
        _, segs = TT.network()
        pairs = {(line, TT.station(a).name, TT.station(b).name) for line, _, a, b in segs}
        self.assertIn(("Red", "Alpha", "Bravo"), pairs)
        self.assertIn(("Red", "Bravo", "Central"), pairs)
        self.assertIn(("Golf", "Central", "Golf"), pairs)
        self.assertFalse([p for p in pairs if p[0] == "Replacement Bus"])

    def test_express_shortcuts_are_left_off_the_map(self):
        where = {"A": (-37.80, 145.00), "B": (-37.80, 145.01), "C": (-37.80, 145.02),
                 "D": (-37.70, 145.10)}
        segs = [("L", "Metro", "A", "B"), ("L", "Metro", "B", "C"), ("L", "Metro", "A", "C"),
                ("L", "Metro", "C", "D")]
        self.assertEqual(neighbours_only(segs, where),
                         [("L", "Metro", "A", "B"), ("L", "Metro", "B", "C"),
                          ("L", "Metro", "C", "D")])

    def test_a_loop_keeps_both_ways_round(self):
        # Two different tracks between two stations, one much longer: both are track.
        where = {"A": (-37.80, 145.00), "B": (-37.80, 145.01), "M": (-37.79, 145.005)}
        segs = [("L", "Metro", "A", "B"), ("L", "Metro", "A", "M"), ("L", "Metro", "B", "M")]
        self.assertEqual(len(neighbours_only(segs, where)), 3)


class TestReach(unittest.TestCase):
    def station(self, name):
        return next(s for s in TT.stations if s.name == name).station_id

    def test_every_station_with_waits_and_changes(self):
        start = at(7, 55)
        found = minutes(TT.reach(self.station("Alpha"), start, 90), start)
        # 8:00 Red: Bravo 8:10, Central 8:20; the 8:25 Blue (a 5-minute change) to Delta 8:40.
        self.assertEqual(found["Bravo"], 15)
        self.assertEqual(found["Central"], 25)
        self.assertEqual(found["Delta"], 45)
        self.assertNotIn("Alpha", found)

    def test_matches_the_trip_planner(self):
        start = at(7, 55)
        found = TT.reach(self.station("Alpha"), start, 90)
        for name in ("Bravo", "Central", "Delta"):
            best = min(j.arrives for j in TT.journeys(self.station("Alpha"), self.station(name),
                                                      start))
            self.assertEqual(found[self.station(name)], best, name)

    def test_a_limit(self):
        start = at(7, 55)
        self.assertEqual(set(minutes(TT.reach(self.station("Alpha"), start, 20), start)),
                         {"Bravo"})

    def test_same_train_under_a_new_number_needs_no_change_time(self):
        start = at(7, 55)
        found = minutes(TT.reach(self.station("Echo"), start, 90), start)
        self.assertEqual(found["Foxtrot"], 35)          # 8:00 Green, on as Purple, 8:30

    def test_metro_to_vline_takes_five_minutes(self):
        start = at(7, 45)
        found = minutes(TT.reach(self.station("Golf"), start, 90), start)
        # Central 8:21: the 8:25 to Delta is too soon between networks; the 8:55 it is.
        self.assertEqual(found["Delta"], 85)

    def test_after_midnight_is_the_day_before(self):
        start = at(0, 25, day=22)
        found = minutes(TT.reach(self.station("Alpha"), start, 30), start)
        self.assertEqual(found["Bravo"], 15)            # the 24:30 trip of the 21st

    def test_needs_a_timezone(self):
        with self.assertRaises(ValueError):
            TT.reach(self.station("Alpha"), datetime(2026, 12, 21, 8, 0), 30)


SAMPLE = ("@lat\t@lon\tname\ttourism\thistoric\tnatural\tamenity\tleisure\topening_hours\tfee\taccess\n"
          "-37.8201\t144.9201\tCentral Museum\tmuseum\t\t\t\t\tMo-Su 10:00-17:00\tyes\t\n"
          "-37.8201\t144.9201\tCentral Museum\tmuseum\tship\t\t\t\t\t\t\n"
          "-37.8210\t144.9190\tBig Gardens\t\t\t\t\tgarden\t\t\t\n"
          "-37.8205\t144.9210\tSmall Reserve\t\t\t\t\tpark\t\t\t\n"
          "-37.8230\t144.9230\tCentral Beach\t\t\tbeach\t\t\t\t\t\n"
          "-37.8190\t144.9195\tFarmers Market\t\t\t\tmarketplace\t\tSu[2] 09:00-13:00\t\t\n"
          "-37.8200\t144.9200\tPrivate Garden\t\t\t\t\tgarden\t\t\tprivate\n"
          "-37.8200\t144.9200\t\ttourism\t\t\t\t\t\t\t\n"
          "-36.0000\t146.0000\tFar Away Museum\tmuseum\t\t\t\t\t\t\t\n")


class TestPlaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stops = [(s.lat, s.lon) for s in TT.stations if s.lat]
        cls.rows = pois.parse(SAMPLE, stops)
        cls.path = pois.save(cls.rows, TMP / "pois.tsv")
        cls.places = pois.Places(cls.path)

    def test_parse_keeps_named_public_places_near_stops_once(self):
        names = [r["name"] for r in self.rows]
        self.assertEqual(names.count("Central Museum"), 1)
        self.assertNotIn("Private Garden", names)
        self.assertNotIn("Far Away Museum", names)
        museum = next(r for r in self.rows if r["name"] == "Central Museum")
        self.assertEqual((museum["group"], museum["kind"], museum["fee"]), ("museum", "Museum", "yes"))

    def test_a_reply_that_isnt_overpass_csv(self):
        with self.assertRaises(ValueError):
            pois.parse("<html>busy</html>", [(-37.8, 144.9)])

    def test_the_query_asks_for_names_and_centres(self):
        q = pois.query(-38, 144, -37, 145)
        self.assertIn("out center", q)
        self.assertIn('["name"]', q)
        self.assertIn("museum", q)

    def test_download_waits_when_the_server_is_busy(self):
        calls, waits = [], []

        def fetch(body):
            calls.append(body)
            if len(calls) < 3:
                raise urllib.error.HTTPError("u", 502, "busy", {}, None)
            return SAMPLE
        rows = pois.download([(-37.82, 144.92)], fetch=fetch, sleep=waits.append, say=lambda _: None)
        self.assertEqual(len(calls), 3)
        self.assertEqual(waits, [30, 90])
        self.assertTrue(rows)

    def test_download_gives_up_on_other_errors(self):
        def fetch(body):
            raise urllib.error.HTTPError("u", 400, "bad", {}, None)
        with self.assertRaises(urllib.error.HTTPError):
            pois.download([(-37.82, 144.92)], fetch=fetch, sleep=lambda _: None, say=lambda _: None)

    def test_day_out_leaves_out_small_reserves(self):
        groups = dict(self.places.day_out(-37.82, 144.92, date(2026, 12, 13)))
        self.assertEqual([p["name"] for p in groups["Parks and gardens"]], ["Big Gardens"])
        self.assertEqual(groups["Museums and galleries"][0]["fee"], "entry fee")
        self.assertEqual(groups["Museums and galleries"][0]["hours"], "open 10 am–5 pm")
        self.assertEqual(groups["Shopping and markets"][0]["hours"],
                         "open 9 am–1 pm (the 2nd Sunday of the month)")
        later = dict(self.places.day_out(-37.82, 144.92, date(2026, 12, 20)))
        self.assertEqual(later["Shopping and markets"][0]["hours"],
                         "open the 2nd Sunday of the month, 9 am–1 pm")

    def test_a_longer_stay_walks_further_and_lists_more(self):
        rows = [dict(self.rows[0], name=f"Museum {i}", group="museum", kind="Museum",
                     lat=f"{-37.82 - i * 0.003:.5f}", hours="", fee="") for i in range(6)]
        places = pois.Places(pois.save(rows, TMP / "stay.tsv"))
        count = lambda stay: sum(len(items) for _, items in
                                 places.day_out(-37.82, 144.92, date(2026, 12, 13), stay=stay))
        self.assertLess(count("2h"), count("half"))
        self.assertLessEqual(count("half"), count("full"))
        self.assertEqual(places.further(-37.82, 144.92, date(2026, 12, 13), stay="2h"), [])

    def test_only_sights_count_as_worth_seeing(self):
        self.assertEqual(self.places.worth_seeing(-37.82, 144.92, 1100),
                         sum(1 for r in self.rows if r["kind"] != "Park"
                             and pois.metres_between(-37.82, 144.92, float(r["lat"]),
                                                     float(r["lon"])) <= 1100))

    def test_food_shopping_and_things_to_do(self):
        text = ("@lat\t@lon\tname\ttourism\thistoric\tnatural\tshop\tamenity\tleisure\topening_hours\tfee\taccess\n"
                "-37.8202\t144.9202\tCorner Cafe\t\t\t\t\tcafe\t\t\t\t\n"
                "-37.8203\t144.9203\tBig Plaza\t\t\t\tmall\t\t\t\t\t\n"
                "-37.8204\t144.9204\tStar Cinemas\t\t\t\t\tcinema\t\t\t\t\n"
                "-37.8205\t144.9205\tKids Playground\t\t\t\t\t\tplayground\t\t\t\n"
                "-37.8350\t144.9200\tFar Cafe\t\t\t\t\tcafe\t\t\t\t\n")
        rows = {r["name"]: r for r in pois.parse(text, [(-37.82, 144.92)])}
        self.assertEqual((rows["Corner Cafe"]["group"], rows["Corner Cafe"]["kind"]), ("food", "Café"))
        self.assertEqual(rows["Big Plaza"]["kind"], "Shopping centre")
        self.assertEqual(rows["Star Cinemas"]["group"], "todo")
        self.assertNotIn("Far Cafe", rows)            # cafés only a short walk from a stop
        places = pois.Places(pois.save(list(rows.values()), TMP / "kinds.tsv"))
        groups = dict(places.day_out(-37.82, 144.92, date(2026, 12, 13)))
        self.assertEqual([p["name"] for p in groups["Things to do"]], ["Star Cinemas", "Kids Playground"])
        self.assertIn("Food and drink", groups)
        self.assertEqual(places.worth_seeing(-37.82, 144.92, 1100), 2)     # not the café or playground
        self.assertEqual(places.highlights(-37.82, 144.92, 1100), (["Star Cinemas", "Big Plaza"], 2))

    def test_a_reserve_when_there_is_no_other_park(self):
        rows = [dict(r) for r in self.rows if r["name"] != "Big Gardens"]
        places = pois.Places(pois.save(rows, TMP / "noparks.tsv"))
        groups = dict(places.day_out(-37.82, 144.92, date(2026, 12, 13)))
        self.assertEqual([p["name"] for p in groups["Parks and gardens"]], ["Small Reserve"])

    def test_at_most_two_parks(self):
        rows = [dict(self.rows[0], name=f"Park {i}", group="park", kind="Park",
                     lat=f"{-37.82 + i / 10000:.5f}") for i in range(5)]
        places = pois.Places(pois.save(rows, TMP / "parks.tsv"))
        groups = dict(places.day_out(-37.82, 144.92, date(2026, 12, 13)))
        self.assertEqual(len(groups["Parks and gardens"]), 2)

    def test_further_afield(self):
        far = [dict(self.rows[0], name="Gold Town", group="see", kind="Attraction",
                    lat="-37.8450", lon="144.9200", hours="", fee=""),
               dict(self.rows[0], name="Far Park", group="park", kind="Park",
                    lat="-37.8400", lon="144.9200", hours="", fee=""),
               dict(self.rows[0], name="Too Far Zoo", group="see", kind="Zoo",
                    lat="-37.8800", lon="144.9200", hours="", fee="")]
        places = pois.Places(pois.save(self.rows + far, TMP / "far.tsv"))
        found = places.further(-37.82, 144.92, date(2026, 12, 13),
                               listed={"Central Museum"})
        self.assertEqual([(p["name"], p["km"]) for p in found], [("Gold Town", 2.8)])

    def test_further_afield_puts_the_big_days_out_first(self):
        far = [dict(self.rows[0], name=n, group=g, kind=k, lat=lat, lon="144.9200", hours="", fee="")
               for n, g, k, lat in (("Small Lookout", "see", "Lookout", "-37.8350"),
                                    ("Old Church", "see", "Attraction", "-37.8360"),
                                    ("City Botanic Gardens", "park", "Garden", "-37.8500"),
                                    ("Gold Museum", "museum", "Museum", "-37.8550"))]
        places = pois.Places(pois.save(self.rows + far, TMP / "far2.tsv"))
        found = places.further(-37.82, 144.92, date(2026, 12, 13))
        self.assertEqual([p["name"] for p in found],
                         ["City Botanic Gardens", "Gold Museum", "Old Church", "Small Lookout"])

    def test_sights_are_kept_further_from_stops_than_parks(self):
        text = SAMPLE + ("-37.8400\t144.9200\tGold Town\tattraction\t\t\t\t\t\t\t\n"
                         "-37.8450\t144.9200\tFar Park\t\t\t\t\tpark\t\t\t\n")
        names = [r["name"] for r in pois.parse(text, [(-37.82, 144.92)])]
        self.assertIn("Gold Town", names)
        self.assertNotIn("Far Park", names)

    def test_a_place_nearer_another_station_says_so(self):
        groups = dict(self.places.day_out(-37.810, 144.920, date(2026, 12, 21),
                                          stations=[("Beach Stop", -37.8232, 144.9232)]))
        beach = groups["By the water"][0]
        self.assertEqual(beach["closer_to"], "Beach Stop")
        self.assertLess(beach["closer_walk"], beach["walk"])


class TestOpeningHours(unittest.TestCase):
    SUN, MON = date(2026, 12, 27), date(2026, 12, 28)

    def test_simple_forms(self):
        self.assertEqual(pois.hours_on("Mo-Fr 09:00-17:00", self.MON), ("open", "9 am–5 pm"))
        self.assertEqual(pois.hours_on("Mo-Fr 09:00-17:00", self.SUN), ("closed", None))
        self.assertEqual(pois.hours_on("24/7", self.SUN), ("open", "all day"))
        self.assertEqual(pois.hours_on("We, Sa-Su 08:00-16:00; Fr 08:00-17:00", self.SUN),
                         ("open", "8 am–4 pm"))
        self.assertEqual(pois.hours_on("Sa-Su 10:00-12:30,13:30-16:00", self.SUN),
                         ("open", "10 am–12:30 pm, 1:30 pm–4 pm"))
        self.assertEqual(pois.hours_on("Mo-Su 10:00-17:00; Su off", self.SUN), ("closed", None))
        self.assertEqual(pois.hours_on("Fr-Mo 10:00-16:00", self.SUN), ("open", "10 am–4 pm"))

    def test_nth_and_last_weekday(self):
        self.assertEqual(pois.hours_on("Su[4] 09:00-13:00", self.SUN), ("open", "9 am–1 pm"))
        self.assertEqual(pois.hours_on("Su[-1] 09:00-13:00", self.SUN), ("open", "9 am–1 pm"))
        self.assertEqual(pois.hours_on("Su[1] 09:00-13:00", self.SUN), ("closed", None))

    def test_anything_else_says_nothing(self):
        for text in ("", "Mo-Su 10:00-17:00; PH closed", "sunrise-sunset", "by appointment",
                     "10:00-17:00; Dec 25 off", "Jan-Mar Sa 10:00-14:00"):
            self.assertIsNone(pois.hours_on(text, self.SUN), text)
            self.assertEqual(pois.hours_words(text, self.SUN), "")


def map_app(places=None):
    tools = Tools(TT, None, None, now=lambda: NOW)
    return App(tools, None, line_colours(TT), places=places)


class TestEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stops = [(s.lat, s.lon) for s in TT.stations if s.lat]
        cls.places = pois.Places(pois.save(pois.parse(SAMPLE, stops), TMP / "p2.tsv"))

    def test_network(self):
        body = map_app().network().body
        names = [s["name"] for s in body["stations"]]
        self.assertIn("Central", names)
        line, a, b = body["segments"][0]
        self.assertIn(body["lines"][line]["line"], {"Red", "Blue", "Green", "Purple", "Golf", "Hotel"})
        self.assertTrue(all(lin["colour"].startswith("#") for lin in body["lines"]))

    def test_explore(self):
        reply = map_app().explore("v", {"from": "Alpha", "time": "07:55", "date": "2026-12-21"})
        self.assertEqual(reply.status, 200, reply.body)
        self.assertEqual(reply.body["from"], "Alpha")
        self.assertEqual(reply.body["leaves"], "7:55 am")
        self.assertEqual([(s["name"], s["minutes"]) for s in reply.body["stations"]][:3],
                         [("Bravo", 15), ("Central", 25), ("Delta", 45)])
        self.assertEqual(reply.body["first_train"], {"departs": "8:00 am", "minutes": 5})

    def test_explore_with_no_train_soon(self):
        reply = map_app().explore("v", {"from": "Alpha", "time": "21:00", "date": "2026-12-21"})
        self.assertEqual(reply.status, 200, reply.body)
        self.assertEqual(reply.body["stations"], [])
        self.assertIsNone(reply.body["first_train"])

    def test_explore_leaving_now_and_your_location(self):
        app = map_app()
        self.assertEqual(app.explore("v", {"from": "Alpha"}).status, 200)
        alpha = next(s for s in TT.stations if s.name == "Alpha")
        reply = app.explore("v", {"from": "Your location",
                                  "location": {"lat": alpha.lat, "lon": alpha.lon}})
        self.assertEqual(reply.status, 200, reply.body)
        self.assertEqual(app.explore("v", {"from": "Your location"}).status, 400)

    def test_explore_refuses_bad_requests(self):
        app = map_app()
        for payload, words in (({}, "From"), ({"from": "Alpha", "date": "next week"}, "day"),
                               ({"from": "Alpha", "date": "2027-02-01"}, "week"),
                               ({"from": "Alpha", "time": "7:55"}, "time"),
                               ({"from": "Alpha", "time": "06:00"}, "passed"),
                               ({"from": "Nowhere Special"}, "station"), ("nope", "JSON")):
            reply = app.explore("v", payload)
            self.assertEqual(reply.status, 400, payload)
            self.assertIn(words, reply.body["error"], payload)

    def test_explore_is_limited(self):
        app = map_app()
        for _ in range(40):
            app.explore("busy", {"from": "Alpha"})
        self.assertEqual(app.explore("busy", {"from": "Alpha"}).status, 429)

    def test_day_out(self):
        reply = map_app(self.places).dayout("v", {"from": "Alpha", "to": "Central",
                                                  "time": "07:55", "date": "2026-12-21"})
        self.assertEqual(reply.status, 200, reply.body)
        body = reply.body
        self.assertEqual((body["go"]["departs"], body["go"]["arrives"]), ("08:00", "08:20"))
        titles = [g["title"] for g in body["groups"]]
        self.assertIn("Museums and galleries", titles)
        self.assertEqual(body["credit"], "© OpenStreetMap contributors")
        self.assertTrue(any("OpenStreetMap" in line for line in body["how"]))
        self.assertIsInstance(body["further"], list)
        self.assertEqual(body["home"]["after"], "12:20 pm")       # arrive 8:20, half a day
        self.assertEqual((body["stay"], body["walk_minutes"]), ("half a day", 20))

    def test_day_out_stays(self):
        app = map_app(self.places)
        ask = {"from": "Alpha", "to": "Central", "time": "07:55", "date": "2026-12-21"}
        full = app.dayout("v", dict(ask, stay="full")).body
        self.assertEqual((full["stay"], full["walk_minutes"], full["home"]["after"]),
                         ("a full day", 30, "3:20 pm"))
        short = app.dayout("v", dict(ask, stay="2h")).body
        self.assertEqual(short["further"], [])
        self.assertEqual(short["home"]["after"], "10:20 am")
        self.assertEqual(app.dayout("v", dict(ask, stay="a week")).status, 400)

    def test_little_to_see_suggests_somewhere_with_more(self):
        delta = next(s for s in TT.stations if s.name == "Delta")
        rows = [{"name": f"Delta Museum {i}", "group": "museum", "kind": "Museum",
                 "lat": f"{delta.lat + i / 10000:.5f}", "lon": f"{delta.lon:.5f}",
                 "hours": "", "fee": ""} for i in range(6)]
        app = map_app(pois.Places(pois.save(rows, TMP / "delta.tsv")))
        body = app.dayout("v", {"from": "Alpha", "to": "Bravo", "time": "07:55",
                                "date": "2026-12-21"}).body
        self.assertTrue(body["few"])
        self.assertEqual(body["elsewhere"][0]["name"], "Delta")
        self.assertEqual(body["elsewhere"][0]["places"], 6)
        busy = app.dayout("v", {"from": "Alpha", "to": "Delta", "time": "07:55",
                                "date": "2026-12-21"}).body
        self.assertFalse(busy["few"])
        self.assertEqual(busy["elsewhere"], [])

    def test_one_stop_on_for_a_full_day(self):
        delta = next(s for s in TT.stations if s.name == "Delta")
        rows = [{"name": n, "group": g, "kind": k, "lat": f"{delta.lat:.5f}", "lon": f"{delta.lon:.5f}",
                 "hours": "", "fee": ""} for n, g, k in (("Delta Cinema", "todo", "Cinema"),
                                                       ("Delta Mall", "market", "Shopping centre"),
                                                       ("Delta Cafe", "food", "Café"))]
        app = map_app(pois.Places(pois.save(rows, TMP / "hop.tsv")))
        bravo = next(s for s in TT.stations if s.name == "Bravo")
        hops = app._one_stop_on(app.map_tools, bravo, datetime(2026, 12, 21, 8, 10, tzinfo=TZ),
                                [bravo], minutes=40)
        self.assertEqual(hops, [{"name": "Delta", "minutes": 30, "places": 2,
                                 "top": ["Delta Cinema", "Delta Mall"]}])
        body = app.dayout("v", {"from": "Alpha", "to": "Bravo", "time": "07:55",
                                "date": "2026-12-21", "stay": "half"}).body
        self.assertEqual(body["one_stop_on"], [])         # full days only

    def test_day_out_past_midnight_goes_home_the_next_day(self):
        app = map_app(self.places)
        with mock.patch.object(app.map_tools, "plan_trip",
                               wraps=app.map_tools.plan_trip) as plan:
            body = app.dayout("v", {"from": "Alpha", "to": "Central", "time": "23:00",
                                    "date": "2026-12-21", "stay": "full"}).body
        self.assertEqual(body["go"]["arrives"], "00:50")          # Tuesday the 22nd
        self.assertEqual(body["home"]["after"], "7:50 am the next day")
        self.assertEqual(plan.call_args.args, ("Central", "Alpha", "07:50", "2026-12-22"))

    def test_day_out_needs_places_and_a_destination(self):
        self.assertEqual(map_app().dayout("v", {"from": "Alpha", "to": "Central"}).status, 503)
        app = map_app(self.places)
        self.assertEqual(app.dayout("v", {"from": "Alpha"}).status, 400)
        self.assertEqual(app.dayout("v", {"from": "Alpha", "to": "Your location"}).status, 400)


class TestMapColours(unittest.TestCase):
    """The map's colours stay readable: white numbers on each Day out group's colour
    (4.5:1, text) and Explore's dots against the map (3:1, graphics)."""
    SOURCE = (Path(__file__).resolve().parent.parent / "compass" / "web" / "static"
              / "map.js").read_text(encoding="utf-8")

    @staticmethod
    def contrast(a, b):
        def lum(h):
            c = [int(h.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)]
            c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
        hi, lo = sorted((lum(a), lum(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    def colours(self, name):
        import re
        block = re.search(name + r" = (.*?);", self.SOURCE, re.S)[1]
        return re.findall(r"#[0-9A-Fa-f]{6}", block)

    def test_group_numbers(self):
        found = self.colours("GROUP_COLOURS")
        self.assertEqual(len(found), len(pois.GROUPS))
        for colour in found:
            self.assertGreaterEqual(self.contrast(colour, "#FFFFFF"), 4.5, colour)

    def test_explore_dots(self):
        found = self.colours("BANDS")
        self.assertEqual(len(found), 5)
        for colour in found:
            self.assertGreaterEqual(self.contrast(colour, "#F4F4F0"), 3, colour)


if __name__ == "__main__":
    unittest.main()
