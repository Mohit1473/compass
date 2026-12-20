"""Plan a Melbourne train trip from the command line.

    python -m compass "Glenferrie" "Flinders St"
    python -m compass "Footscray" "Anzac" --at 08:30 --date 2026-12-21
    python -m compass "Glenferrie" "Flinders St" --live

Uses the timetable database (python -m compass.build) and, with --live, the live feed
(TRANSPORT_VIC_API_KEY in .env).
"""
import argparse
import sys
from datetime import date, datetime, time

from .config import TZ, load_env, secret, timetable_path
from .live import LiveError, LiveFeed
from .status import journey_status, link_live
from .timetable import Timetable


def pick(tt, text):
    matches = tt.find_station(text)
    if not matches:
        sys.exit(f"No station matches '{text}'.")
    station, score = matches[0]
    if score < 0.8 and len(matches) > 1:
        options = ", ".join(s.name for s, _ in matches[:3])
        print(f"'{text}' is unclear; using {station.name} (also close: {options})")
    return station


def minutes_late(seconds):
    if seconds is None:
        return ""
    m = round(seconds / 60)
    return "on time" if m == 0 else (f"{m} min late" if m > 0 else f"{-m} min early")


def main(argv=None):
    p = argparse.ArgumentParser(description="Plan a Melbourne train trip.")
    p.add_argument("origin")
    p.add_argument("destination")
    p.add_argument("--at", help="leave at or after HH:MM (default: now)")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.add_argument("--live", action="store_true", help="add live delays and cancellations")
    args = p.parse_args(argv)

    load_env()
    tt = Timetable(timetable_path())
    origin, destination = pick(tt, args.origin), pick(tt, args.destination)
    now = datetime.now(TZ)
    day = date.fromisoformat(args.date) if args.date else now.date()
    at = time.fromisoformat(args.at) if args.at else now.time()
    when = datetime.combine(day, at, tzinfo=TZ)
    if not tt.covers(day):
        print(f"Note: the timetable covers {tt.meta['valid_from']} to {tt.meta['valid_to']};"
              " rebuild it from a newer GTFS download for this date.")

    trips = {}
    if args.live:
        try:
            raw, feed_time = LiveFeed(secret("TRANSPORT_VIC_API_KEY")).trip_updates()
            trips, counts = link_live(raw, tt, when.date())
            print(f"Live data as of {feed_time:%H:%M:%S}: {len(trips)} of {len(raw)} trains"
                  " linked to the timetable")
        except LiveError as e:
            print(f"Live data unavailable ({e}); showing the timetable only.")

    journeys = tt.journeys(origin.station_id, destination.station_id, when)
    print(f"\n{origin.name} to {destination.name}, leaving after {when:%a %d %b %H:%M}\n")
    if not journeys:
        print("No trains in the next two hours.")
        return 0
    for j in journeys:
        changes = "direct" if not j.changes else (
            "same train continues" if all(j.stays_on) else f"{j.changes} change")
        print(f"{j.departs:%H:%M} -> {j.arrives:%H:%M}  {j.minutes} min, {changes}")
        status = journey_status(j, trips, tt) if trips else None
        for i, leg in enumerate(j.legs):
            line = f"    {leg.line} line to {leg.headsign or leg.to_station}"
            if leg.platform:
                line += f", platform {leg.platform}"
            if leg.replacement_bus:
                line += " (replacement bus)"
            print(line + f": {leg.from_station} {leg.departs:%H:%M} -> "
                         f"{leg.to_station} {leg.arrives:%H:%M}")
            if status:
                s = status["legs"][i]
                if not s.known:
                    print("      live: no update for this train yet")
                elif s.cancelled:
                    print("      live: CANCELLED")
                else:
                    print(f"      live: departs {minutes_late(s.departure_delay)},"
                          f" arrives {minutes_late(s.arrival_delay)}")
        if status and not status["works"]:
            print("    ! This option no longer works with the live times.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
