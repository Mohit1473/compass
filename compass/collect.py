"""Collect delay history from the live feeds, about once a minute, until stopped.

    python -m compass.collect                 # runs until you press Ctrl+C
    python -m compass.collect --once          # one poll, then stop (a quick check)
    python -m compass.history                 # what has been collected so far

Leave it running in its own terminal: every day of history makes the on-time odds
better. It uses one call per network per minute, well under the feeds' limit of 24,
so the planner and the probe can still use the live data while it runs. If a feed
fails it says so and tries again next minute; it never stops on its own.
"""
import argparse
import sys
import time
from contextlib import closing
from datetime import datetime, timezone

from .config import TZ, load_env, secret, timetable_path
from .history import Recorder, connect, history_path
from .live import LiveError, LiveFeed, NETWORK_PATHS
from .timetable import Timetable


def poll_once(feeds, recorder, now=None):
    """Poll every network once and store what came back. Returns a status line."""
    now = now or datetime.now(timezone.utc)
    parts = []
    for feed in feeds:
        try:
            trips, _ = feed.trip_updates()
        except LiveError as e:
            recorder.log_poll(feed.network, 0, 0, str(e), now)
            parts.append(f"{feed.network}: failed ({e})")
            continue
        counts = recorder.record(trips, now, network=feed.network)
        recorder.log_poll(feed.network, counts["trains"], counts["linked"], None, now)
        parts.append(f"{feed.network}: {counts['trains']} trains, {counts['linked']} linked")
    return f"{now.astimezone(TZ):%H:%M:%S}  " + " | ".join(parts)


def main(argv=None, sleep=time.sleep):
    p = argparse.ArgumentParser(description="Record live train delays into the history.")
    p.add_argument("--interval", type=int, default=60, help="seconds between polls (min 30)")
    p.add_argument("--once", action="store_true", help="poll once, then stop")
    args = p.parse_args(argv)
    interval = max(args.interval, 30)

    load_env()
    key = secret("TRANSPORT_VIC_API_KEY")
    if not key:
        print("No TRANSPORT_VIC_API_KEY in .env yet: run python -m compass.setkey first.")
        return 1
    if not timetable_path().exists():
        print("No timetable yet: run python -m compass.build D:\\gtfs first.")
        return 1
    feeds = [LiveFeed(key, network=n) for n in NETWORK_PATHS]
    tt = Timetable(timetable_path())
    with closing(connect()) as db, closing(tt.db):
        recorder = Recorder(db, tt)
        print(f"Collecting into {history_path()} every {interval} s. Press Ctrl+C to stop.")
        try:
            while True:
                print(poll_once(feeds, recorder), flush=True)
                if args.once:
                    break
                sleep(interval)
        except KeyboardInterrupt:
            print("\nStopped. Run python -m compass.history to see what was collected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
