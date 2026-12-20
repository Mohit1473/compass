"""The delay collector: what gets stored, how updates replace earlier readings, and
that a failing feed never stops collection."""
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from compass import collect, history
from compass.config import TZ
from compass.history import Recorder, connect, summary
from compass.live import LiveError, StopUpdate, TripStatus
from compass.timetable import Timetable, build
from tests.fixtures import build_vline_zip, build_zip

TMP = TT = None
MON = date(2026, 12, 21)


def setUpModule():
    global TMP, TT
    TMP = Path(tempfile.mkdtemp())
    build([build_zip(TMP / "metro.zip", ptv_ids=True), build_vline_zip(TMP / "vline.zip")],
          TMP / "tt.db")
    TT = Timetable(TMP / "tt.db")


def tearDownModule():
    TT.db.close()
    shutil.rmtree(TMP, ignore_errors=True)


def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(MON.year, MON.month, MON.day, h, m, tzinfo=TZ)


def update(stop, scheduled, delay, seq=1, skipped=False):
    when = at(scheduled) + timedelta(seconds=delay)
    return StopUpdate(stop, seq, delay, delay, when, when, skipped)


def trip(live_id, updates, cancelled=False):
    return TripStatus(live_id, "R", "20261221", cancelled, updates)


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.rec = Recorder(self.db, TT)

    def tearDown(self):
        self.db.close()

    def obs(self, live_id, stop):
        return self.db.execute("SELECT * FROM observations WHERE live_trip_id=? AND stop_id=?",
                               (live_id, stop)).fetchone()

    def test_stores_trip_and_stop_delays(self):
        # A newer timetable version of 02-RED--1-WD-7001 (Alpha 10:00, Bravo 10:10).
        live = {"02-RED--80-WD-7001": trip("02-RED--80-WD-7001", [
            update("ALP1", "10:00", 120, 1), update("BRA1", "10:10", 180, 2)])}
        counts = self.rec.record(live, at("10:01"))
        self.assertEqual((counts["trains"], counts["linked"], counts["stops"]), (1, 1, 2))
        t = self.db.execute("SELECT * FROM trips").fetchone()
        self.assertEqual((t["trip_id"], t["network"], t["line"]), ("02-RED--1-WD-7001", "Metro", "Red"))
        o = self.obs("02-RED--80-WD-7001", "BRA1")
        self.assertEqual((o["delay"], o["station_id"]), (180, "vic:rail:BRA"))
        self.assertEqual(o["scheduled"], int(at("10:10").timestamp()))

    def test_later_poll_replaces_the_reading(self):
        live = lambda d: {"02-RED--1-WD-7001": trip("02-RED--1-WD-7001", [update("BRA1", "10:10", d, 2)])}
        self.rec.record(live(60), at("10:02"))
        self.rec.record(live(240), at("10:06"))
        o = self.obs("02-RED--1-WD-7001", "BRA1")
        self.assertEqual(o["delay"], 240)
        self.assertEqual(o["observed_at"], int(at("10:06").timestamp()))
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM observations").fetchone()[0], 1)

    def test_unlinked_trip_kept_without_a_timetable_id(self):
        self.rec.record({"01-ZZZ--1-V1-9999": trip("01-ZZZ--1-V1-9999", [update("CENV", "11:00", 0)])},
                        at("11:00"))
        t = self.db.execute("SELECT * FROM trips").fetchone()
        self.assertIsNone(t["trip_id"])
        self.assertEqual(t["network"], "V/Line")

    def test_extra_train_kept_as_its_feeds_network(self):
        live_id = "vic:02RED:_:H:vpt._Red_Z999_20261221"
        self.rec.record({live_id: trip(live_id, [update("vic:rail:BRA", "13:00", 60)])},
                        at("13:00"), network="Metro")
        t = self.db.execute("SELECT * FROM trips").fetchone()
        self.assertEqual((t["network"], t["trip_id"]), ("Metro", None))
        self.assertEqual(self.obs(live_id, "vic:rail:BRA")["station_id"], "vic:rail:BRA")

    def test_network_from_id_prefix_when_feed_unknown(self):
        self.assertEqual(history._network("vic:01GEL:_:H:x_1_20261221"), "V/Line")
        self.assertEqual(history._network("02-FKN--1-T2-1"), "Metro")
        self.assertEqual(history._network("weird"), "Unknown")

    def test_cancelled_and_skipped_are_not_delays(self):
        self.rec.record({
            "02-RED--1-WD-7002": trip("02-RED--1-WD-7002", [], cancelled=True),
            "02-RED--1-WD-7001": trip("02-RED--1-WD-7001", [update("BRA1", "10:10", 0, 2, skipped=True)]),
        }, at("10:05"))
        self.assertEqual(self.db.execute(
            "SELECT cancelled FROM trips WHERE live_trip_id='02-RED--1-WD-7002'").fetchone()[0], 1)
        o = self.obs("02-RED--1-WD-7001", "BRA1")
        self.assertIsNone(o["delay"])
        self.assertEqual(o["skipped"], 1)

    def test_summary_per_network(self):
        self.rec.record({
            "02-RED--1-WD-7001": trip("02-RED--1-WD-7001", [update("ALP1", "10:00", 30)]),
            "01-GOL--1-V1-0001": trip("01-GOL--1-V1-0001", [update("GOL1", "07:50", 90)]),
        }, at("10:00"))
        s = summary(self.db)
        self.assertEqual(set(s), {"Metro", "V/Line"})
        self.assertEqual(s["V/Line"]["linked"], 1)
        self.assertEqual(s["Metro"]["stop_observations"], 1)


class FakeFeed:
    def __init__(self, network, result):
        self.network, self.result = network, result

    def trip_updates(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result, None


class CollectTests(unittest.TestCase):
    def test_one_failing_network_does_not_stop_the_other(self):
        db = connect(":memory:")
        rec = Recorder(db, TT)
        feeds = [FakeFeed("Metro", {"02-RED--1-WD-7001": trip("02-RED--1-WD-7001", [update("ALP1", "10:00", 0)])}),
                 FakeFeed("V/Line", LiveError("V/Line live feed returned HTTP 503"))]
        line = collect.poll_once(feeds, rec, at("10:00"))
        self.assertIn("Metro: 1 trains, 1 linked", line)
        self.assertIn("V/Line: failed", line)
        errors = db.execute("SELECT network, error FROM polls WHERE error IS NOT NULL").fetchall()
        self.assertEqual([r["network"] for r in errors], ["V/Line"])
        db.close()

    def test_main_once_without_key_explains(self):
        with mock.patch.object(collect, "load_env"), mock.patch.object(collect, "secret", return_value=None), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(collect.main(["--once"]), 1)
        self.assertIn("setkey", out.getvalue())

    def test_main_once_polls_and_never_prints_the_key(self):
        key = "SECRET-KEY-123"
        hist = TMP / "hist.db"
        fake = lambda k, network: FakeFeed(network, {})
        with mock.patch.object(collect, "load_env"), mock.patch.object(collect, "secret", return_value=key), \
                mock.patch.object(collect, "timetable_path", return_value=TMP / "tt.db"), \
                mock.patch.object(collect, "LiveFeed", side_effect=fake), \
                mock.patch.object(collect, "connect", side_effect=lambda: connect(hist)), \
                mock.patch.object(collect, "history_path", return_value=hist), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(collect.main(["--once"]), 0)
        self.assertNotIn(key, out.getvalue())
        self.assertIn("Metro: 0 trains", out.getvalue())

    def test_history_command_with_nothing_collected(self):
        with mock.patch.object(history, "history_path", return_value=TMP / "none.db"), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(history.main(), 1)
        self.assertIn("python -m compass.collect", out.getvalue())


if __name__ == "__main__":
    unittest.main()
