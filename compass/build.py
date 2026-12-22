"""Build the timetable database from Victoria's GTFS download.

    python -m compass.build D:\\gtfs                       # Metro + V/Line (folders 2 and 1)
    python -m compass.build path\\to\\google_transit.zip ...  # or name the zips yourself
    python -m compass.build --download                     # fetch PTV's download first (servers)

The PTV download has one folder per network: "2" is Metro Trains and "1" is V/Line.
Given the download folder, Compass builds both into one timetable so trips can
change between them. The timetable covers a few months at a time, so rebuild it
when a new download comes out.
"""
import os
import re
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .config import timetable_path
from .live import USER_AGENT
from .timetable import build

# PTV's own GTFS Schedule download (about 200 MB, updated weekly). COMPASS_GTFS_URL
# can point elsewhere (a mirror), but only over HTTPS.
GTFS_URL = "https://data.ptv.vic.gov.au/downloads/gtfs.zip"

# Folder in the PTV download -> network. Metro first: where a station appears in
# both, its Metro name and platforms are kept.
FOLDERS = (("2", "Metro"), ("1", "V/Line"))


def find_zips(arg):
    """A folder (the whole download) -> its Metro and V/Line zips; a zip -> itself."""
    path = Path(arg)
    if path.is_dir():
        found = [path / folder / "google_transit.zip" for folder, _ in FOLDERS]
        return [z for z in found if z.exists()]
    return [path]


def download(folder, url=None):
    """Fetch the GTFS download into `folder`, keeping only the Metro and V/Line zips
    (folders 2 and 1). Returns the folder, laid out like the unzipped download."""
    url = url or os.environ.get("COMPASS_GTFS_URL") or GTFS_URL
    if not url.startswith("https://"):
        raise ValueError("the GTFS download must come over HTTPS")
    folder = Path(folder)
    whole = folder / "gtfs.zip"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=600) as resp:  # nosec B310  # https only, checked above
        with open(whole, "wb") as out:
            shutil.copyfileobj(resp, out, 1 << 20)
    wanted = {f for f, _ in FOLDERS}
    with zipfile.ZipFile(whole) as z:
        for name in z.namelist():
            m = re.search(r"(?:^|/)(\d+)/google_transit\.zip$", name)
            if m and m[1] in wanted:
                target = folder / m[1] / "google_transit.zip"
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
    whole.unlink()
    return folder


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "--download":
        with tempfile.TemporaryDirectory() as tmp:
            print("Downloading PTV's timetable (about 200 MB)...")
            sys.stdout.flush()
            return main([str(download(tmp))])
    zips = [z for arg in argv for z in find_zips(arg)]
    if not zips:
        print(f"No google_transit.zip found in folders 2 or 1 under {argv[0]}.")
        return 1
    missing = [z for z in zips if not z.exists()]
    if missing:
        print(f"Not found: {', '.join(str(m) for m in missing)}")
        return 1
    summary = build(zips, timetable_path())
    print(f"Built {timetable_path()} ({summary['networks']})")
    print(f"  {summary['stations']} stations, {summary['trips']:,} trips, "
          f"{summary['stop_times']:,} stop times")
    print(f"  valid {summary['valid_from']} to {summary['valid_to']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
