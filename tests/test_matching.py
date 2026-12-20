"""Linking live trips to the timetable when the live feed uses a newer version."""
import shutil
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

from compass.config import TZ
from compass.live import StopUpdate, TripStatus
from compass.status import link_live
from compass.timetable import Timetable, build
from tests.fixtures import build_zip

TMP = TT = None
MON = date(2026, 12, 21)
SAT = date(2026, 12, 19)


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build(build_zip(TMP / "gtfs.zip", ptv_ids=True), TMP / "timetable.db")
    TT = Timetable(TMP / "timetable.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def live_trip(trip_id, day, stop="ALP1", scheduled=None, delay=60):
    updates = []
    if scheduled:
        when = at(day, scheduled) + timedelta(seconds=delay)
        updates = [StopUpdate(stop, 1, delay, delay, when, when)]
    return TripStatus(trip_id, "R:RED:", day.strftime("%Y%m%d"), False, updates)


class TestTripKey(unittest.TestCase):
    def test_key_drops_the_version(self):
        self.assertEqual(Timetable.trip_key("02-FKN--80-T3-4960"), ("02", "FKN", "T3", "4960"))
        self.assertEqual(Timetable.trip_key("02-ALM--78-T5_WD07-2374"),
                         ("02", "ALM", "T5_WD07", "2374"))
        self.assertIsNone(Timetable.trip_key("RED-WD-0"))


class TestMatch(unittest.TestCase):
    def test_exact_id(self):
        self.assertEqual(TT.match_live_trip("02-RED--1-WD-7001", MON), ("02-RED--1-WD-7001", "exact"))

    def test_newer_version_matches_by_number(self):
        self.assertEqual(TT.match_live_trip("02-RED--80-WD-7001", MON,
                                            [("ALP1", at(MON, "10:00"))]),
                         ("02-RED--1-WD-7001", "number"))

    def test_day_decides_between_weekday_and_weekend(self):
        self.assertEqual(TT.match_live_trip("02-RED--80-WE-7001", SAT)[0], "02-RED--1-WE-7001")
        self.assertEqual(TT.match_live_trip("02-RED--80-WD-7001", SAT)[1],
                         "no train with that number runs that day")

    def test_times_decide_between_versions(self):
        self.assertEqual(TT.match_live_trip("02-RED--80-WD-7002", MON,
                                            [("ALP1", at(MON, "12:30"))])[0], "02-RED--2-WD-7002")
        self.assertEqual(TT.match_live_trip("02-RED--80-WD-7002", MON)[1],
                         "more than one possible train")

    def test_times_that_disagree_are_rejected(self):
        self.assertEqual(TT.match_live_trip("02-RED--80-WD-7001", MON,
                                            [("ALP1", at(MON, "10:20"))])[1],
                         "times don't agree with the timetable")

    def test_station_id_works_as_well_as_platform(self):
        self.assertEqual(TT.match_live_trip("02-RED--80-WD-7001", MON,
                                            [("vic:rail:ALP", at(MON, "10:00"))])[1], "number")


class TestExtraTrains(unittest.TestCase):
    def test_extra_train_is_named_not_guessed(self):
        self.assertEqual(TT.match_live_trip("vic:02SUY:_:H:vpt._Sunbury_Z557_20261221", MON),
                         (None, "extra train not in the timetable"))
        self.assertEqual(TT.match_live_trip("nonsense", MON), (None, "unrecognised id"))


class TestLinkLive(unittest.TestCase):
    def test_link_uses_scheduled_time_from_delay(self):
        trips = {"02-RED--80-WD-7001": live_trip("02-RED--80-WD-7001", MON, scheduled="10:00", delay=180),
                 "02-RED--80-WD-7002": live_trip("02-RED--80-WD-7002", MON, scheduled="12:00"),
                 "02-ZZZ--80-WD-9999": live_trip("02-ZZZ--80-WD-9999", MON, scheduled="12:00")}
        linked, counts = link_live(trips, TT)
        self.assertEqual(set(linked), {"02-RED--1-WD-7001", "02-RED--1-WD-7002"})
        self.assertIs(linked["02-RED--1-WD-7001"], trips["02-RED--80-WD-7001"])
        self.assertEqual(counts["number"], 2)
        self.assertEqual(counts["no train with that number runs that day"], 1)


if __name__ == "__main__":
    unittest.main()
