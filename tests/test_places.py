"""Suburbs: the ABS download, name matching, nearest stations, and the agent tool."""
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

from compass import places
from compass.agent.core import parse_simple, render
from compass.agent import guard
from compass.agent.tools import Tools
from compass.config import TZ
from compass.places import Suburbs, download, km_between, save, split_name
from compass.timetable import Timetable, build
from tests.fixtures import build_zip

TMP = TT = SUBURBS = None
NOW = datetime(2026, 12, 21, 7, 55, tzinfo=TZ)

# Test stations sit from Alpha (-37.80, 144.90) to Foxtrot (-37.85, 144.95).
ROWS = [("Kilo", "", -37.845, 144.945),                 # between Echo and Foxtrot
        ("Ascot", "Ballarat", -37.5, 143.8),             # same name, two towns
        ("Ascot", "Greater Bendigo", -36.7, 144.3),
        ("St Lima", "", -37.81, 144.905),
        ("Mount Zulu", "", -37.83, 144.93)]


def setUpModule():
    global TMP, TT, SUBURBS
    TMP = Path(tempfile.mkdtemp())
    build(build_zip(TMP / "g.zip"), TMP / "tt.db")
    TT = Timetable(TMP / "tt.db")
    SUBURBS = Suburbs(save(ROWS, TMP / "suburbs.csv"))


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


def feature(name, lon, lat):
    return {"attributes": {"sal_name_2021": name}, "geometry": {"points": [[lon, lat]]}}


class TestDownload(unittest.TestCase):
    def test_pages_until_done_and_cleans_names(self):
        pages = [
            {"features": [feature("Richmond (Vic.)", 144.99, -37.82),
                          feature("Ascot (Ballarat - Vic.)", 143.8, -37.5)],
             "exceededTransferLimit": True},
            {"features": [feature("Point Cook", 144.75, -37.91),
                          feature("Nowhere", 151.2, -33.9)]},       # outside Victoria
        ]
        urls, naps = [], []
        def fetch(url):
            urls.append(url)
            return pages.pop(0)
        rows = download(fetch, sleep=naps.append)
        self.assertEqual(rows, [("Richmond", "", -37.82, 144.99), ("Ascot", "Ballarat", -37.5, 143.8),
                                ("Point Cook", "", -37.91, 144.75)])
        self.assertIn("resultOffset=0", urls[0])
        self.assertIn("resultOffset=2", urls[1])
        self.assertIn("state_code_2021%3D%272%27", urls[0])        # Victoria only
        self.assertEqual(naps, [1])                                 # polite pause between pages

    def test_service_error_is_reported(self):
        with self.assertRaises(RuntimeError):
            download(lambda url: {"error": {"message": "busy"}}, sleep=lambda s: None)

    def test_split_name(self):
        self.assertEqual(split_name("Richmond (Vic.)"), ("Richmond", ""))
        self.assertEqual(split_name("Ascot (Greater Bendigo - Vic.)"), ("Ascot", "Greater Bendigo"))
        self.assertEqual(split_name("Deer Park"), ("Deer Park", ""))


class TestSuburbs(unittest.TestCase):
    def test_exact_typo_and_suffix(self):
        self.assertEqual(SUBURBS.find("kilo")[0][0], "Kilo")
        self.assertEqual(SUBURBS.find("Mount Zulu, VIC")[0][0], "Mount Zulu")
        self.assertEqual(SUBURBS.find("Mt Zulu")[0][0], "Mount Zulu")
        self.assertEqual(SUBURBS.find("Saint Lima")[0][0], "St Lima")
        self.assertEqual(SUBURBS.find("Mount Zulo")[0][0], "Mount Zulu")   # typo

    def test_unknown_place_is_not_guessed(self):
        self.assertEqual(SUBURBS.find("Narnia"), [])
        self.assertEqual(SUBURBS.find(""), [])

    def test_same_name_two_towns(self):
        self.assertEqual([r[1] for r in SUBURBS.find("Ascot")], ["Ballarat", "Greater Bendigo"])

    def test_nearest_stations(self):
        near = Suburbs.nearest_stations(TT, -37.845, 144.945)
        self.assertEqual({s.name for s, _ in near[:2]}, {"Echo", "Foxtrot"})
        self.assertLess(near[0][1], 1.0)

    def test_distance(self):
        self.assertAlmostEqual(km_between(-37.8, 144.9, -37.8, 144.9), 0.0)
        self.assertAlmostEqual(km_between(-37.0, 145.0, -38.0, 145.0), 111.2, delta=0.2)


class TestTool(unittest.TestCase):
    def tools(self):
        return Tools(TT, None, None, now=lambda: NOW, suburbs=SUBURBS)

    def test_nearest_stations_tool(self):
        r = self.tools().call("nearest_stations", {"place": "Kilo"})
        stations = r["places"][0]["nearest_stations"]
        self.assertIn(stations[0]["station"], ("Echo", "Foxtrot"))
        self.assertIn("km in a straight line", stations[0]["distance"])

    def test_two_towns_same_name_asks_which(self):
        r = self.tools().call("nearest_stations", {"place": "Ascot"})
        self.assertEqual(len(r["places"]), 2)
        self.assertIn("ask which", r["note_two_places"])

    def test_trip_from_a_suburb_without_a_station_uses_the_nearest(self):
        r = self.tools().call("plan_trip", {"origin": "Kilo", "destination": "Alpha"})
        self.assertIn(r["from"], ("Echo", "Foxtrot"))
        self.assertIn("Kilo has no train station, so this uses the nearest", r["station_notes"][0])
        self.assertIn("Other nearby stations", r["station_notes"][0])

    def test_two_towns_same_name_in_a_trip_asks_which(self):
        r = self.tools().call("plan_trip", {"origin": "Ascot", "destination": "Alpha"})
        self.assertIn("Ask the user which place", r["error"])

    def test_unknown_place(self):
        self.assertIn("isn't a Victorian suburb",
                      self.tools().call("nearest_stations", {"place": "Narnia"})["error"])

    def test_without_the_suburb_list(self):
        r = Tools(TT, now=lambda: NOW).call("nearest_stations", {"place": "Kilo"})
        self.assertIn("python -m compass.places download", r["error"])

    def test_offline_reader_and_render(self):
        name, args = parse_simple("I live in Kilo")
        self.assertEqual((name, args), ("nearest_stations", {"place": "kilo"}))
        result = self.tools().call(name, args)
        text = render([{"tool": name, "args": args, "result": result}])
        self.assertIn("Nearest stations to Kilo", text)
        self.assertEqual(guard.unsupported(text, [result]), [])


class TestCommand(unittest.TestCase):
    def test_no_list_yet(self):
        with mock.patch.object(places, "suburbs_path", return_value=TMP / "missing.csv"), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(places.main(["Kilo"]), 1)
        self.assertIn("python -m compass.places download", out.getvalue())

    def test_download_command(self):
        with mock.patch.object(places, "download", return_value=ROWS), \
                mock.patch.object(places, "saved_path", return_value=TMP / "dl.csv"), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(places.main(["download"]), 0)
        self.assertIn("Saved 5 suburbs", out.getvalue())
        self.assertIn("Australian Bureau of Statistics", out.getvalue())
        self.assertTrue((TMP / "dl.csv").exists())

    def test_busy_service_is_tried_again(self):
        import urllib.error
        calls, waits = [], []

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake(req, timeout):
            calls.append(req.full_url)
            if len(calls) < 3:
                raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, None)
            return Reply(b'{"features": []}')
        with mock.patch.object(places.urllib.request, "urlopen", fake):
            self.assertEqual(places._http("https://example.test/q", sleep=waits.append,
                                          say=lambda _: None), {"features": []})
        self.assertEqual(waits, [10, 30])

    def test_other_errors_are_not_retried(self):
        import urllib.error

        def fake(req, timeout):
            raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, None)
        with mock.patch.object(places.urllib.request, "urlopen", fake), \
                self.assertRaises(urllib.error.HTTPError):
            places._http("https://example.test/q", sleep=lambda _: None, say=lambda _: None)

    def test_the_saved_copy_is_used_without_a_local_one(self):
        with mock.patch.object(places, "data_dir", return_value=TMP / "nowhere"):
            self.assertEqual(places.suburbs_path(), places.saved_path())


if __name__ == "__main__":
    unittest.main()
