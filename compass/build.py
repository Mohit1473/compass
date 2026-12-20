"""Build the timetable database from Victoria's GTFS download.

    python -m compass.build D:\\gtfs                       # Metro + V/Line (folders 2 and 1)
    python -m compass.build path\\to\\google_transit.zip ...  # or name the zips yourself

The PTV download has one folder per network: "2" is Metro Trains and "1" is V/Line.
Given the download folder, Compass builds both into one timetable so trips can
change between them. The timetable covers a few months at a time, so rebuild it
when a new download comes out.
"""
import sys
from pathlib import Path

from .config import timetable_path
from .timetable import build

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


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(__doc__)
        return 2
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
