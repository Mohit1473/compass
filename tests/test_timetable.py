import shutil
import tempfile
import unittest
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from compass.config import TZ
from compass.timetable import Timetable, build, service_day_start, short_name
from tests.fixtures import build_zip

TMP = None
TT = None


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build(build_zip(TMP / "gtfs.zip"), TMP / "timetable.db")
    TT = Timetable(TMP / "timetable.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


MON = date(2026, 12, 21)      # a Monday
SAT = date(2026, 12, 19)


def at(day, hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def sid(name):
    return TT.find_station(name)[0][0].station_id


class TestBuild(unittest.TestCase):
    def test_summary_and_validity(self):
        self.assertEqual(TT.meta["valid_from"], "20261201")
        self.assertEqual(TT.meta["valid_to"], "20270301")
        self.assertTrue(TT.covers(MON))
        self.assertFalse(TT.covers(date(2027, 4, 1)))

    def test_only_stations_with_trains_are_kept(self):
        self.assertEqual({s.name for s in TT.stations},
                         {"Alpha", "Bravo", "Central", "Delta", "Echo", "Foxtrot"})

    def test_rejects_a_zip_that_isnt_gtfs(self):
        bad = TMP / "bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("readme.txt", "hello")
        with self.assertRaises(ValueError):
            build(bad, TMP / "bad.db")
        self.assertFalse((TMP / "bad.db").exists())

    def test_missing_database_explains_how_to_build(self):
        with self.assertRaises(FileNotFoundError) as ctx:
            Timetable(TMP / "nope.db")
        self.assertIn("python -m compass.build", str(ctx.exception))

    def test_short_names(self):
        self.assertEqual(short_name("Flinders Street Railway Station"), "Flinders Street")
        self.assertEqual(short_name("Flagstaff Station"), "Flagstaff")


class TestStationSearch(unittest.TestCase):
    def test_exact_case_and_suffixes(self):
        for text in ("Central", "central station", "CENTRAL Railway Station", "central stn"):
            self.assertEqual(TT.find_station(text)[0][0].name, "Central", text)

    def test_typos_and_prefixes(self):
        self.assertEqual(TT.find_station("Centrl")[0][0].name, "Central")
        self.assertEqual(TT.find_station("Fox")[0][0].name, "Foxtrot")

    def test_nonsense_finds_nothing(self):
        self.assertEqual(TT.find_station("zzzzqqq"), [])
        self.assertEqual(TT.find_station("   "), [])

    def test_lines_at_a_station(self):
        self.assertEqual(TT.lines_at(sid("Central")), ["Blue", "Green", "Purple", "Red"])

    def test_platforms(self):
        self.assertEqual(TT.stop_ids(sid("Central")), {"CEN1", "CEN2"})


class TestCalendar(unittest.TestCase):
    def test_weekday_and_weekend(self):
        self.assertEqual(TT.services_on(MON), {"WD"})
        self.assertEqual(TT.services_on(SAT), {"WE"})

    def test_public_holiday_runs_the_weekend_timetable(self):
        self.assertEqual(TT.services_on(date(2026, 12, 25)), {"WE"})

    def test_outside_the_calendar(self):
        self.assertEqual(TT.services_on(date(2027, 6, 1)), set())

    def test_service_day_starts_at_noon_minus_12h(self):
        # Ordinary day: local midnight.
        self.assertEqual(service_day_start(MON).astimezone(TZ),
                         datetime(2026, 12, 21, 0, 0, tzinfo=TZ))
        # Daylight saving starts 4 Oct 2026 in Melbourne: noon minus 12h is 11 pm the night before.
        start = service_day_start(date(2026, 10, 4))
        self.assertEqual(start.astimezone(TZ).hour, 23)
        self.assertEqual(start.astimezone(TZ).date(), date(2026, 10, 3))


class TestJourneys(unittest.TestCase):
    def test_direct_trains_soonest_first(self):
        js = TT.journeys(sid("Alpha"), sid("Central"), at(MON, "07:50"), max_changes=0)
        self.assertEqual([f"{j.departs:%H:%M}" for j in js][:3], ["08:00", "08:05", "08:30"])
        self.assertEqual(js[0].minutes, 20)
        self.assertEqual((js[0].line, js[0].platform), ("Red", "1"))

    def test_replacement_buses_are_flagged_and_can_be_excluded(self):
        js = TT.journeys(sid("Alpha"), sid("Central"), at(MON, "08:01"), max_changes=0)
        self.assertTrue(js[0].replacement_bus)
        self.assertEqual(js[0].line, "Red")
        js = TT.journeys(sid("Alpha"), sid("Central"), at(MON, "08:01"), max_changes=0,
                         include_replacement=False)
        self.assertFalse(any(j.replacement_bus for j in js))

    def test_weekend_uses_weekend_trips(self):
        js = TT.journeys(sid("Alpha"), sid("Central"), at(SAT, "07:00"), max_changes=0)
        self.assertEqual([f"{j.departs:%H:%M}" for j in js], ["09:00"])

    def test_after_midnight_finds_the_previous_days_late_trip(self):
        tuesday = MON + timedelta(days=1)
        js = TT.journeys(sid("Alpha"), sid("Central"), at(tuesday, "00:10"), max_changes=0)
        self.assertEqual(f"{js[0].departs:%a %H:%M}", "Tue 00:30")
        self.assertEqual(js[0].service_date, MON)

    def test_wrong_direction_finds_nothing(self):
        self.assertEqual(TT.journeys(sid("Central"), sid("Alpha"), at(MON, "07:00")), [])

    def test_same_station_finds_nothing(self):
        self.assertEqual(TT.journeys(sid("Alpha"), sid("Alpha"), at(MON, "07:00")), [])

    def test_one_change_with_time_to_change(self):
        js = TT.journeys(sid("Alpha"), sid("Delta"), at(MON, "07:50"))
        first = js[0]
        self.assertEqual(first.changes, 1)
        self.assertEqual([leg.line for leg in first.legs], ["Red", "Blue"])
        self.assertEqual(f"{first.departs:%H:%M}-{first.arrives:%H:%M}", "08:00-08:40")
        self.assertGreaterEqual(first.legs[1].departs - first.legs[0].arrives, TT.MIN_CHANGE)
        self.assertEqual(first.stays_on, [False])

    def test_a_change_needs_at_least_two_minutes(self):
        # The 08:05 bus reaches Central 08:45; the 08:55 Blue is the next possible connection.
        for j in TT.journeys(sid("Alpha"), sid("Delta"), at(MON, "07:50")):
            for a, b, stay in zip(j.legs, j.legs[1:], j.stays_on):
                self.assertTrue(stay or b.departs - a.arrives >= TT.MIN_CHANGE)

    def test_same_train_continuing_under_a_new_number(self):
        [j] = TT.journeys(sid("Echo"), sid("Foxtrot"), at(MON, "07:50"))
        self.assertEqual([leg.line for leg in j.legs], ["Green", "Purple"])
        self.assertEqual(j.stays_on, [True])            # 0-minute "change": same train

    def test_staying_on_is_not_a_change(self):
        [j] = TT.journeys(sid("Echo"), sid("Foxtrot"), at(MON, "07:50"))
        self.assertEqual((len(j.legs), j.changes), (2, 0))

    def test_beaten_options_are_dropped(self):
        js = TT.journeys(sid("Alpha"), sid("Delta"), at(MON, "07:50"), limit=10)
        for a in js:
            for b in js:
                if a is not b:
                    self.assertFalse(b.departs >= a.departs and b.arrives <= a.arrives
                                     and b.changes <= a.changes
                                     and (b.departs, b.arrives) != (a.departs, a.arrives))

    def test_needs_an_aware_time(self):
        with self.assertRaises(ValueError):
            TT.journeys(sid("Alpha"), sid("Central"), datetime(2026, 12, 21, 8, 0))

    def test_trip_stops(self):
        stops = TT.trip_stops("RED-WD-1", MON)
        self.assertEqual([s["station"] for s in stops], ["Alpha", "Bravo", "Central"])
        self.assertEqual(f"{stops[1]['arrives']:%H:%M}", "08:10")


if __name__ == "__main__":
    unittest.main()
