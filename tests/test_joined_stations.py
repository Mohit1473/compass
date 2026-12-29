"""Changing trains by walking between two joined stations (Flinders Street and Town
Hall), and the interchanges where a branch line ends."""
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from compass import timetable
from compass.config import TZ
from compass.timetable import Timetable, _walks, build
from tests.fixtures import build_vline_zip, build_zip


class TestJoinedStations(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.zips = [build_zip(self.dir / "m.zip"), build_vline_zip(self.dir / "v.zip")]

    def open(self):
        build(self.zips, self.dir / "tt.db")
        tt = Timetable(self.dir / "tt.db")
        self.addCleanup(tt.db.close)
        return tt, {s.name: s.station_id for s in tt.stations}

    def test_train_stations_side_by_side_are_linked(self):
        flinders = ("f", "", -37.81827, 144.96710, "train")
        town_hall = ("t", "", -37.81705, 144.96700, "train")
        walks = {(a, b): secs for a, b, secs in _walks([flinders, town_hall])}
        self.assertEqual(set(walks), {("f", "t"), ("t", "f")})
        self.assertGreater(walks["f", "t"], 120)

    def test_a_trip_can_walk_to_the_joined_station(self):
        tt, ids = self.open()
        # Pretend Bravo and Echo are joined, five minutes apart. No train links them.
        when = datetime(2026, 12, 21, 7, 55, tzinfo=TZ)
        self.assertEqual(tt.journeys(ids["Alpha"], ids["Echo"], when), [])
        tt._walk_map = {ids["Bravo"]: [(ids["Echo"], 300)], ids["Echo"]: [(ids["Bravo"], 300)]}
        trip = tt.journeys(ids["Alpha"], ids["Echo"], when)[0]
        self.assertEqual((trip.legs[-1].to_station, trip.arrives.strftime("%H:%M")), ("Bravo", "08:15"))
        self.assertEqual(tt.reach(ids["Alpha"], when)[ids["Echo"]].strftime("%H:%M"), "08:15")

    def test_a_station_where_a_branch_ends_is_an_interchange(self):
        def names(tt):
            return {tt.station(h).name for h in tt.hubs}
        with mock.patch.object(timetable, "HUB_MIN_LINES", 99):
            with mock.patch.object(timetable, "HUB_MIN_ENDS", 3):
                self.assertIn("Central", names(self.open()[0]))      # trains end here
            with mock.patch.object(timetable, "HUB_MIN_ENDS", 999):
                self.assertEqual(names(self.open()[0]), set())
