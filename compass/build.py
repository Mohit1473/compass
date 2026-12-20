"""Build the timetable database from Melbourne's GTFS download.

    python -m compass.build path\\to\\google_transit.zip

Use the Metro Trains zip (folder "2" in the PTV GTFS download). The timetable covers a
few months at a time, so rebuild it when a new download comes out.
"""
import sys

from .config import timetable_path
from .timetable import build


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__)
        return 2
    summary = build(argv[0], timetable_path())
    print(f"Built {timetable_path()}")
    print(f"  {summary['stations']} stations, {summary['trips']:,} trips, "
          f"{summary['stop_times']:,} stop times")
    print(f"  valid {summary['valid_from']} to {summary['valid_to']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
