import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from compass import build as build_cli
from tests.fixtures import build_tram_zip, build_vline_zip, build_zip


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

    def _whole_download(self):
        """A stand-in for PTV's gtfs.zip: folders 1, 2 and a tram folder to skip."""
        whole = self.tmp / "whole.zip"
        import zipfile
        with zipfile.ZipFile(whole, "w") as z:
            z.write(self.tmp / "gtfs" / "2" / "google_transit.zip", "2/google_transit.zip")
            z.write(self.tmp / "gtfs" / "1" / "google_transit.zip", "1/google_transit.zip")
            z.write(build_tram_zip(self.tmp / "tram.zip"), "3/google_transit.zip")
            z.writestr("4/google_transit.zip", b"buses, not wanted")
        return whole

    def test_download_keeps_trains_and_trams(self):
        whole = self._whole_download()

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.close()

        target = self.tmp / "dl"
        target.mkdir()
        with mock.patch("urllib.request.urlopen", return_value=Response(whole.read_bytes())):
            build_cli.download(target)
        self.assertEqual(sorted(p.name for p in target.iterdir()), ["1", "2", "3"])
        self.assertEqual([z.parent.name for z in build_cli.find_zips(target)], ["2", "1", "3"])

    def test_download_must_be_https(self):
        with self.assertRaises(ValueError):
            build_cli.download(self.tmp, "http://example.com/gtfs.zip")

    def test_empty_folder_explains(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(build_cli.main([str(empty)]), 1)
        self.assertIn("No google_transit.zip", out.getvalue())


if __name__ == "__main__":
    unittest.main()
