import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from compass import build as build_cli
from tests.fixtures import build_vline_zip, build_zip


class BuildCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "gtfs" / "2").mkdir(parents=True)
        (self.tmp / "gtfs" / "1").mkdir(parents=True)
        build_zip(self.tmp / "gtfs" / "2" / "google_transit.zip")
        build_vline_zip(self.tmp / "gtfs" / "1" / "google_transit.zip")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_folder_finds_metro_then_vline(self):
        zips = build_cli.find_zips(self.tmp / "gtfs")
        self.assertEqual([z.parent.name for z in zips], ["2", "1"])

    def test_builds_both_from_the_download_folder(self):
        db = self.tmp / "tt.db"
        out = io.StringIO()
        with mock.patch.object(build_cli, "timetable_path", return_value=db), redirect_stdout(out):
            self.assertEqual(build_cli.main([str(self.tmp / "gtfs")]), 0)
        self.assertIn("Metro, V/Line", out.getvalue())
        self.assertTrue(db.exists())

    def test_empty_folder_explains(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build_cli.main([str(empty)]), 1)
        self.assertIn("No google_transit.zip", out.getvalue())


if __name__ == "__main__":
    unittest.main()
