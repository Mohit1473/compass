"""Check the live feed works with your key and lines up with the timetable.

    python -m compass.probe

Prints what each feed returned (never the key). Run it once after adding
TRANSPORT_VIC_API_KEY to .env.
"""
import statistics
import sys
from datetime import datetime

from .config import TZ, load_env, secret, timetable_path
from .live import NETWORK_PATHS, LiveError, LiveFeed
from .status import link_live
from .timetable import Timetable


def describe_key(key):
    """Say what the saved key looks like without revealing it."""
    kinds = []
    if any(c.isalpha() for c in key):
        kinds.append("letters")
    if any(c.isdigit() for c in key):
        kinds.append("digits")
    others = sorted({c for c in key if not c.isalnum()})
    if others:
        kinds.append("symbols " + " ".join(repr(c) for c in others))
    notes = []
    if any(ord(c) > 126 or ord(c) < 33 for c in key):
        notes.append("contains hidden or unusual characters: copy it again")
    if ":" in key or "=" in key:
        notes.append("looks like a label was copied with it")
    return (f"Saved key: {len(key)} characters ({', '.join(kinds)})"
            + (f". Warning: {'; '.join(notes)}" if notes else ""))


class _Skip(Exception):
    """A feed this network doesn't publish."""


def check_network(feed, tt, now):
    """Print what one network's feeds returned. True if all of them worked."""
    ok = True
    try:
        trips, at = feed.trip_updates()
        age = (now - at).total_seconds() if at else None
        print(f"Trip updates: {len(trips)} trips"
              + (f", feed time {at:%H:%M:%S} ({age:.0f} s old)" if at else ""))
        delays = [u.departure_delay if u.departure_delay is not None else u.arrival_delay
                  for t in trips.values() for u in t.updates[:1]]
        delays = [d for d in delays if d is not None]
        if delays:
            print(f"  Current delay per train: median {statistics.median(delays) / 60:.1f} min,"
                  f" worst {max(delays) / 60:.1f} min, {sum(d >= 300 for d in delays)} trains"
                  f" 5+ min late")
        print(f"  Cancelled: {sum(t.cancelled for t in trips.values())}")
        if tt and trips:
            linked, counts = link_live(trips, tt, now.date())
            matched = counts["exact"] + counts["number"]
            print(f"  Matched to the timetable: {matched} of {len(trips)}"
                  f" ({matched / max(len(trips), 1):.0%}): {counts['exact']} exact,"
                  f" {counts['number']} by train number (times checked)")
            misses = {k: v for k, v in counts.items() if k not in ("exact", "number")}
            if misses:
                print("  Not matched: " + ", ".join(f"{v} {k}" for k, v in misses.items()))
                kept = {id(t) for t in linked.values()}
                examples = [tid for tid, t in trips.items() if id(t) not in kept][:3]
                print(f"  Examples: {examples}")
            if matched < 0.8 * len(trips):
                ok = False
                print("  ! Under 80% matched. Rebuild from the latest GTFS download"
                      " (python -m compass.build D:\\gtfs).")
    except LiveError as e:
        ok = False
        print(f"Trip updates: FAILED ({e})")
    if not feed.has_alerts:
        print(f"Service alerts: not published for {feed.network}")
    try:
        if not feed.has_alerts:
            raise _Skip
        alerts, at = feed.alerts()
        active = [a for a in alerts if a.active_at(now)]
        print(f"Service alerts: {len(alerts)} ({len(active)} active now)")
        for a in active[:3]:
            print(f"  - [{a.effect}] {a.header[:100]}")
    except _Skip:
        pass
    except LiveError as e:
        ok = False
        print(f"Service alerts: FAILED ({e})")
    try:
        n, at = feed.positions_count()
        print(f"Vehicle positions: {n} trains")
    except LiveError as e:
        ok = False
        print(f"Vehicle positions: FAILED ({e})")
    return ok


def main():
    load_env()
    key = secret("TRANSPORT_VIC_API_KEY")
    if not key:
        print("No TRANSPORT_VIC_API_KEY in .env yet. See README: Getting the API keys.")
        return 1
    print(describe_key(key))
    tt = Timetable(timetable_path()) if timetable_path().exists() else None
    now = datetime.now(TZ)
    ok = True
    for network in NETWORK_PATHS:
        print(f"\n== {network} ==")
        ok = check_network(LiveFeed(key, network=network), tt, now) and ok
    print("\nOK: live data is working." if ok else "\nSome checks failed; see above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
