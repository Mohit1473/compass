"""Metro and V/Line built together: shared stations, separate calendars, changes."""
import shutil
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from compass.config import TZ
from compass.timetable import Timetable, build, feed_code, short_name
from tests.fixtures import build_vline_zip, build_zip

TMP = TT = None
MON = date(2026, 12, 21)
SAT = date(2026, 12, 19)


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build([build_zip(TMP / "metro.zip"), build_vline_zip(TMP / "vline.zip")], TMP / "tt.db")
    TT = Timetable(TMP / "tt.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def sid(name):
    return TT.find_station(name)[0][0].station_id


class TestBuild(unittest.TestCase):
    def test_both_networks_recorded(self):
        self.assertEqual(TT.meta["networks"], "Metro, V/Line")
        self.assertEqual(TT.meta["trips"], str(11 + 4))   # 11 Metro + 4 V/Line

    def test_shared_station_appears_once(self):
        names = [s.name for s in TT.stations]
        self.assertEqual(names.count("Central"), 1)
        self.assertIn("Golf", names)

    def test_calendars_kept_apart(self):
        # Metro's "WD" runs Mon-Fri; V/Line's "WD" runs Saturdays only.
        self.assertIn("1:WD", TT.services_on(MON))
        self.assertNotIn("01:WD", TT.services_on(MON))
        self.assertIn("01:WD", TT.services_on(SAT))

    def test_saturday_only_vline_trip(self):
        sat = TT.journeys(sid("Golf"), sid("Central"), at(SAT, "09:00"))
        self.assertEqual([j.trip_id for j in sat], ["01-GOL--1-WD-0004"])
        mon = TT.journeys(sid("Golf"), sid("Central"), at(MON, "09:45"))
        self.assertEqual(mon, [])

    def test_feed_code_and_names(self):
        self.assertEqual(feed_code(["aus:vic:vic-01-ART:"]), "01")
        self.assertEqual(feed_code(["R:RED:"]), "")
        self.assertEqual(short_name("St Albans Railway Station (St Albans)"), "St Albans")
        self.assertIn("Hotel", [s.name for s in TT.stations])


class TestChanges(unittest.TestCase):
    def test_change_between_networks_needs_five_minutes(self):
        j = TT.journeys(sid("Golf"), sid("Delta"), at(MON, "07:45"))[0]
        self.assertEqual([leg.network for leg in j.legs], ["V/Line", "Metro"])
        self.assertEqual(j.legs[1].departs, at(MON, "08:55"))   # not the 08:25
        self.assertEqual(j.stays_on, [False])

    def test_vline_end_to_start_is_a_change_not_the_same_train(self):
        j = TT.journeys(sid("Golf"), sid("Hotel"), at(MON, "08:25"))[0]
        self.assertEqual(j.changes, 1)
        self.assertEqual(j.stays_on, [False])
        self.assertEqual((j.legs[1].departs - j.legs[0].arrives).seconds, 120)

    def test_metro_continuation_proven_by_block(self):
        j = TT.journeys(sid("Echo"), sid("Foxtrot"), at(MON, "07:55"))[0]
        self.assertEqual(j.stays_on, [True])
        self.assertEqual(j.legs[0].block_id, j.legs[1].block_id)


class TestSearch(unittest.TestCase):
    def test_weak_guesses_are_not_offered(self):
        self.assertEqual(TT.find_station("airport"), [])
        self.assertEqual(TT.find_station("Golf")[0][0].name, "Golf")


if __name__ == "__main__":
    unittest.main()
