"""On-time odds: which readings count, which group is used, shrinkage, deadlines,
and the backtest against simple baselines. History here is made up."""
import io
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest import mock

from compass import odds
from compass.config import TZ
from compass.history import connect
from compass.odds import Odds, backtest, band_of, day_type, train_key

MON = datetime(2026, 12, 21, tzinfo=TZ)      # a Monday


def at(day_offset, hhmm):
    h, m = map(int, hhmm.split(":"))
    return (MON + timedelta(days=day_offset)).replace(hour=h, minute=m)


OPEN = []


class History:
    """Writes trips and stop readings straight into an in-memory history."""

    def __init__(self):
        self.db = connect(":memory:")
        OPEN.append(self.db)
        self.n = 0

    def add(self, when, delay, station="vic:rail:FSS", line="Belgrave", network="Metro",
            trip_id=None, reading_offset=60, skipped=False):
        self.n += 1
        live = f"live-{self.n}"
        service_date = when.strftime("%Y%m%d")
        scheduled = int(when.timestamp())
        self.db.execute("INSERT INTO trips VALUES (?,?,?,?,?,?,?,?)",
                        (live, service_date, trip_id or f"02-BEG--1-T2-{self.n:04d}", network,
                         line, 0, scheduled, scheduled))
        self.db.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?)",
                        (live, service_date, "S1", station, 1, scheduled,
                         None if skipped else delay, int(skipped),
                         scheduled + delay + reading_offset))
        return self

    def many(self, day, hhmm, delays, **kw):
        for i, d in enumerate(delays):
            self.add(at(day, hhmm) + timedelta(minutes=i % 30), d, **kw)
        return self


class Base(unittest.TestCase):
    def tearDown(self):
        while OPEN:
            OPEN.pop().close()


class TestBandsAndKeys(Base):
    def test_bands(self):
        self.assertEqual(band_of(at(0, "05:59")), "early morning")
        self.assertEqual(band_of(at(0, "08:15")), "morning peak")
        self.assertEqual(band_of(at(0, "12:00")), "middle of the day")
        self.assertEqual(band_of(at(0, "17:00")), "evening peak")
        self.assertEqual(band_of(at(0, "23:59")), "evening")
        self.assertEqual(band_of(at(0, "00:30")), "early morning")

    def test_day_types(self):
        self.assertEqual(day_type(at(0, "08:00")), "weekday")
        self.assertEqual(day_type(at(5, "08:00")), "Saturday")
        self.assertEqual(day_type(at(6, "08:00")), "Sunday")
        # 12:30 am on Monday is Sunday night's service; 3 am on Monday is Monday's.
        self.assertEqual(day_type(at(0, "00:30")), "Sunday")
        self.assertEqual(day_type(at(0, "03:00")), "weekday")
        self.assertEqual(day_type(at(6, "01:00")), "Saturday")

    def test_train_key_ignores_version_and_pattern(self):
        self.assertEqual(train_key("02-SUY--1-T5-Z026"), ("SUY", "Z026"))
        self.assertEqual(train_key("02-SUY--80-T3-Z026"), ("SUY", "Z026"))
        self.assertIsNone(train_key(None))


class TestWhichReadingsCount(Base):
    def test_only_readings_taken_at_or_after_arrival(self):
        h = History()
        h.add(at(0, "08:00"), 60, reading_offset=30)        # counts: after arrival
        h.add(at(0, "08:05"), 60, reading_offset=-90)       # counts: within grace
        h.add(at(0, "08:10"), 60, reading_offset=-600)      # a prediction, not an outcome
        h.add(at(0, "08:15"), 0, skipped=True)              # skipped stop
        self.assertEqual(len(Odds(h.db).samples), 2)


class TestEstimate(Base):
    def test_not_enough_history_says_so(self):
        h = History().many(0, "08:00", [0] * 5)
        e = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(0, "08:10"))
        self.assertFalse(e.enough)
        self.assertEqual(e.trips, 5)
        self.assertIn("not enough history", e.describe())
        self.assertIsNone(e.chance_by(300))

    def test_most_specific_group_with_enough_trips(self):
        h = History()
        h.many(0, "08:00", [0] * 30)                                  # station, peak: on time
        h.many(0, "08:00", [600] * 30, station="vic:rail:RMD")        # elsewhere: late
        e = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(0, "08:10"))
        self.assertTrue(e.enough)
        self.assertEqual(e.group, "this line at this station, weekday morning peak")
        self.assertEqual(e.trips, 30)

    def test_falls_back_to_the_line_when_the_station_is_thin(self):
        h = History()
        h.many(0, "08:00", [0] * 5)
        h.many(0, "08:00", [400] * 40, station="vic:rail:RMD")
        e = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(0, "08:10"))
        self.assertEqual(e.group, "this line, weekday morning peak")
        self.assertEqual(e.trips, 45)

    def test_shrinkage_stops_never_late_claims(self):
        h = History()
        h.many(0, "08:00", [0] * 20)                                  # 20 on time here
        h.many(0, "08:00", [400] * 80, station="vic:rail:RMD")        # line mostly late
        e = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(0, "08:10"))
        self.assertEqual(e.group, "this line at this station, weekday morning peak")
        self.assertGreater(e.late[5], 0.2)        # pulled up from 0% by the broader group
        self.assertLess(e.late[5], 0.5)           # but still mostly this station's record

    def test_shares_and_delays(self):
        h = History().many(0, "08:00", [0] * 16 + [200] * 2 + [700] * 2)
        e = Odds(h.db, shrink=0).estimate("vic:rail:FSS", "Belgrave", at(0, "08:10"))
        self.assertAlmostEqual(e.late[2], 0.2)
        self.assertAlmostEqual(e.late[5], 0.1)
        self.assertAlmostEqual(e.late[10], 0.1)
        self.assertEqual(e.median_delay, 0)

    def test_chance_by_deadline_rises_with_spare_time(self):
        h = History().many(0, "08:00", [0] * 10 + [120] * 5 + [400] * 5)
        e = Odds(h.db, shrink=0).estimate("vic:rail:FSS", "Belgrave", at(0, "08:10"))
        self.assertAlmostEqual(e.chance_by(0), 0.5)
        self.assertAlmostEqual(e.chance_by(180), 0.75)
        self.assertAlmostEqual(e.chance_by(600), 1.0)

    def test_this_train_used_when_known(self):
        h = History()
        for day in range(0, 5):
            for _ in range(5):
                h.add(at(day, "08:12"), 300, trip_id="02-BEG--1-T2-8812")
        h.many(0, "08:00", [0] * 40)
        e = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(0, "08:12"), train=("BEG", "8812"))
        self.assertEqual(e.group, "this train at this station")
        self.assertEqual(e.trips, 25)

    def test_late_night_history_says_nothing_about_the_morning_peak(self):
        # Only Sunday-night trips on this line: a weekday 8 am question must not use them.
        h = History().many(6, "23:00", [0] * 60)
        e = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(7, "08:10"))
        self.assertFalse(e.enough)

    def test_percentages_never_claim_certainty(self):
        from compass.odds import pct
        self.assertEqual((pct(0.0), pct(0.004), pct(0.5), pct(0.996), pct(1.0)),
                         ("under 1%", "under 1%", "50%", "over 99%", "over 99%"))

    def test_weekend_kept_apart_from_weekdays(self):
        h = History().many(0, "08:00", [600] * 30).many(5, "08:00", [0] * 30)
        sat = Odds(h.db).estimate("vic:rail:FSS", "Belgrave", at(5, "08:10"))
        self.assertIn("Saturday", sat.group)
        self.assertLess(sat.late[5], 0.1)


class TestBacktest(Base):
    def test_needs_two_days(self):
        h = History().many(0, "08:00", [0] * 30)
        self.assertIsNone(backtest(h.db))

    def test_beats_the_baselines_when_patterns_repeat(self):
        h = History()
        for day in range(3):
            h.many(day, "08:00", [600] * 30)                          # peak: always late
            h.many(day, "12:00", [0] * 30)                            # midday: on time
        r = backtest(h.db)
        self.assertEqual(r["train_days"], 2)
        self.assertLess(r["brier: model"], r["brier: network average"])
        self.assertLess(r["brier: model"], r["brier: timetable is always right"])


class TestCommand(Base):
    def test_no_history_explains(self):
        with mock.patch.object(odds, "history_path") as path, redirect_stdout(io.StringIO()) as out:
            path.return_value.exists.return_value = False
            self.assertEqual(odds.main(["summary"]), 1)
        self.assertIn("python -m compass.collect", out.getvalue())


if __name__ == "__main__":
    unittest.main()


class TestPlannerShowsOdds(Base):
    def test_planner_prints_history_and_deadline(self):
        import shutil, tempfile
        from pathlib import Path
        from compass import __main__ as cli
        from compass.timetable import build
        from tests.fixtures import build_zip
        tmp = Path(tempfile.mkdtemp())
        try:
            build(build_zip(tmp / "g.zip"), tmp / "tt.db")
            h = History()
            # 30 Red line arrivals at Central around 08:20 on weekdays, a third 3 min late.
            for i in range(30):
                h.add(at(0, "08:00") + timedelta(minutes=i), 180 if i % 3 == 0 else 0,
                      station="vic:rail:CEN", line="Red")
            with mock.patch.object(cli, "timetable_path", return_value=tmp / "tt.db"), \
                    mock.patch.object(cli, "_load_odds", return_value=Odds(h.db, shrink=0)), \
                    mock.patch.object(cli, "load_env"), redirect_stdout(io.StringIO()) as out:
                cli.main(["Alpha", "Central", "--at", "07:58", "--date", "2026-12-21", "--by", "08:21"])
            text = out.getvalue()
            self.assertIn("history: under 1% of trips 5+ min late, 33% 2+ min", text)
            self.assertIn("chance of arriving by 08:21: 67%", text)
            self.assertIn("timetabled to arrive after 08:21", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
