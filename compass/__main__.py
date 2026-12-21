"""Plan a Melbourne train trip from the command line.

    python -m compass "Glenferrie" "Flinders St"
    python -m compass "Footscray" "Anzac" --at 08:30 --date 2026-12-21
    python -m compass "Glenferrie" "Flinders St" --live
    python -m compass "Glenferrie" "Flinders St" --at 08:10 --by 09:00

Uses the timetable database (python -m compass.build) and, with --live, the live feed
(TRANSPORT_VIC_API_KEY in .env).
"""
import argparse
import sys
from contextlib import closing
from datetime import date, datetime, time, timedelta

from .config import TZ, load_env, secret, timetable_path
from .history import connect, history_path
from .live import LiveError, LiveNetworks
from .odds import Odds, pct, train_key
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


def _load_odds():
    """The on-time odds model if any history has been collected, else None."""
    if not history_path().exists():
        return None
    with closing(connect()) as db:
        return Odds(db)


def main(argv=None):
    p = argparse.ArgumentParser(description="Plan a Victorian train trip (Metro and V/Line).")
    p.add_argument("origin")
    p.add_argument("destination")
    p.add_argument("--at", help="leave at or after HH:MM (default: now)")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.add_argument("--live", action="store_true", help="add live delays and cancellations")
    p.add_argument("--by", help="arrive by HH:MM: show the chance of making it, from history")
    args = p.parse_args(argv)

    load_env()
    tt = Timetable(timetable_path())
    try:
        return _plan(args, tt)
    finally:
        tt.db.close()


def _plan(args, tt):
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
            raw, feed_time, errors = LiveNetworks(secret("TRANSPORT_VIC_API_KEY")).trip_updates()
            trips, counts = link_live(raw, tt, when.date())
            print(f"Live data as of {feed_time:%H:%M:%S}: {len(trips)} of {len(raw)} trains"
                  " linked to the timetable")
            for network, error in errors.items():
                print(f"  {network} live data unavailable ({error})")
        except LiveError as e:
            print(f"Live data unavailable ({e}); showing the timetable only.")

    odds = _load_odds()
    deadline = None
    if args.by:
        deadline = datetime.combine(day, time.fromisoformat(args.by), tzinfo=TZ)
        if deadline <= when:
            deadline += timedelta(days=1)

    journeys = tt.journeys(origin.station_id, destination.station_id, when)
    print(f"\n{origin.name} to {destination.name}, leaving after {when:%a %d %b %H:%M}\n")
    if not journeys:
        print("No trains in the next two hours.")
        return 0
    for j in journeys:
        changes = "direct" if not j.changes else (
            "same train continues" if all(j.stays_on) else
            f"{j.changes} change{'s' if j.changes > 1 else ''}")
        print(f"{j.departs:%H:%M} -> {j.arrives:%H:%M}  {j.minutes} min, {changes}")
        status = journey_status(j, trips, tt) if trips else None
        for i, leg in enumerate(j.legs):
            if i > 0 and j.stays_on[i - 1]:
                continue                    # shown with the leg before: same train
            end = leg
            while j.legs.index(end) < len(j.legs) - 1 and j.stays_on[j.legs.index(end)]:
                end = j.legs[j.legs.index(end) + 1]
            line = f"    {leg.line} line" + (" (V/Line)" if leg.network == "V/Line" else "") + \
                f" to {end.headsign or end.to_station}"
            if leg.platform:
                line += f", platform {leg.platform}"
            if leg.replacement_bus:
                line += " (replacement bus)"
            print(line + f": {leg.from_station} {leg.departs:%H:%M} -> "
                         f"{end.to_station} {end.arrives:%H:%M}")
            if end is not leg:
                print(f"      stay on: the train continues as a {end.line} line service"
                      f" at {leg.to_station}")
            if status:
                s = status["legs"][i]
                if not s.known:
                    print("      live: no update for this train yet")
                elif s.cancelled:
                    print("      live: CANCELLED")
                else:
                    print(f"      live: departs {minutes_late(s.departure_delay)},"
                          f" arrives {minutes_late(status['legs'][j.legs.index(end)].arrival_delay)}")
        if odds is not None:
            last = j.legs[-1]
            e = odds.estimate(last.to_station_id, last.line, last.arrives,
                              train_key(last.trip_id), last.network)
            line = f"      history: {e.describe()}"
            if deadline and last.arrives > deadline:
                line += f"; timetabled to arrive after {deadline:%H:%M}"
            elif deadline and e.enough:
                # "By 9:00" includes arriving any time in the 9:00 minute.
                spare = (deadline - last.arrives).total_seconds() + 59
                line += f"; chance of arriving by {deadline:%H:%M}: {pct(e.chance_by(spare))}"
            print(line)
        if status and not status["works"]:
            print("    ! This option no longer works with the live times.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
