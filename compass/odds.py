"""On-time odds from the collected delay history.

    python -m compass.odds summary                          # how much history there is
    python -m compass.odds station "Flinders St" --line Belgrave --at 08:30
    python -m compass.odds backtest                         # is it better than guessing?

How a number is worked out, so it can be explained in one sentence:

1. Only real outcomes count: a stop's delay is used only if the feed's last reading
   was taken when the train had reached it (not an earlier prediction). Skipped
   stops are left out; cancellations are counted separately.
2. The history is searched from most specific to most general and the first group
   with enough trips is used:
       this train (same line and train number) at this station, same kind of day
       this line at this station, same time of day and kind of day
       this line anywhere, same time of day and kind of day
       the whole network (Metro or V/Line), same time of day and kind of day
   Every group is the same time of day and kind of day: a quiet Sunday night says
   nothing about a weekday morning peak.
3. The answer is pulled a little toward the next, broader group (shrinkage), so a
   small group can't claim "never late" from a handful of trips:
       chance = (late trips + S x broader chance) / (trips + S)
4. Every answer carries its sample size and which group it came from. Below the
   minimum anywhere, the answer is "not enough history yet", never a guess.
"""
import argparse
import sqlite3
import sys
from bisect import bisect_right
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .config import TZ
from .history import connect, history_path
from .timetable import Timetable

# Local times of day (minutes after midnight) -> band name.
BANDS = ((0, "early morning"), (6 * 60, "morning peak"), (9 * 60 + 30, "middle of the day"),
         (15 * 60 + 30, "evening peak"), (19 * 60, "evening"))
THRESHOLDS = (2, 5, 10)              # "more than N minutes late"
MIN_SAMPLES = 20                     # trips a group needs before it is used
SHRINK = 10                          # how strongly a group is pulled toward the broader one
READING_GRACE = 120                  # seconds: a reading this close before arrival counts


def pct(p):
    """A chance for people: never 0% or 100%, which history can't show."""
    if p < 0.01:
        return "under 1%"
    if p > 0.99:
        return "over 99%"
    return f"{p:.0%}"


def band_of(when):
    minute = when.hour * 60 + when.minute
    starts = [start for start, _ in BANDS]
    return BANDS[bisect_right(starts, minute) - 1][1]


def day_type(when):
    """'weekday', 'Saturday' or 'Sunday'. Trains before 3 am belong to the previous
    day's timetable (a 12:30 am train on Monday is Sunday night's last service)."""
    if when.hour < 3:
        when = when - timedelta(days=1)
    return ("weekday", "weekday", "weekday", "weekday", "weekday", "Saturday",
            "Sunday")[when.weekday()]


def train_key(trip_id):
    """('SUY', 'Z026') for '02-SUY--1-T5-Z026': the line code and train number,
    which stay the same from one timetable version to the next."""
    key = Timetable.trip_key(trip_id or "")
    return (key[1], key[3]) if key else None


@dataclass
class Sample:
    delay: int                       # seconds late at the stop (negative = early)
    scheduled: datetime              # local
    station_id: str
    line: str
    network: str
    train: tuple | None
    service_date: str

    @property
    def band(self):
        return band_of(self.scheduled)

    @property
    def day(self):
        return day_type(self.scheduled)


@dataclass
class Estimate:
    enough: bool
    group: str                       # which history this came from, in words
    trips: int                       # trips in that group
    late: dict = field(default_factory=dict)      # {2: 0.18, 5: 0.04, 10: 0.01}
    median_delay: int | None = None  # seconds
    p90_delay: int | None = None
    delays: list = field(default_factory=list, repr=False)   # sorted, for deadlines
    broader: "Estimate | None" = field(default=None, repr=False)
    shrink: int = SHRINK

    def chance_by(self, spare_seconds):
        """Chance of arriving no more than spare_seconds late (shrunk like the rest)."""
        if not self.enough:
            return None
        on_time = bisect_right(self.delays, spare_seconds)
        prior = self.broader.chance_by(spare_seconds) if self.broader and self.broader.enough \
            else on_time / len(self.delays)
        return (on_time + self.shrink * prior) / (len(self.delays) + self.shrink)

    def describe(self):
        if not self.enough:
            return f"not enough history yet ({self.trips} trips so far)"
        return (f"{pct(self.late[5])} of trips 5+ min late, {pct(self.late[2])} 2+ min"
                f" ({self.trips} trips: {self.group})")


class Odds:
    def __init__(self, db, min_samples=MIN_SAMPLES, shrink=SHRINK, before=None):
        """db: an open history database. before: only use service days before this
        'YYYYMMDD' (for backtesting)."""
        self.min_samples = min_samples
        self.shrink = shrink
        self.samples = self._load(db, before)

    @staticmethod
    def _load(db, before):
        sql = ("SELECT o.delay, o.scheduled, o.station_id, o.service_date, t.line, t.network,"
               " t.trip_id FROM observations o JOIN trips t USING (live_trip_id, service_date)"
               " WHERE o.delay IS NOT NULL AND o.skipped = 0 AND o.scheduled IS NOT NULL"
               " AND o.station_id IS NOT NULL AND t.line IS NOT NULL"
               " AND o.observed_at >= o.scheduled + o.delay - ?")
        args = [READING_GRACE]
        if before:
            sql += " AND o.service_date < ?"
            args.append(before)
        return [Sample(r["delay"], datetime.fromtimestamp(r["scheduled"], TZ), r["station_id"],
                       r["line"], r["network"], train_key(r["trip_id"]), r["service_date"])
                for r in db.execute(sql, args)]

    def _groups(self, station_id, line, when, train=None, network=None):
        band, day = band_of(when), day_type(when)
        groups = []
        if train:
            groups.append(("this train at this station",
                           lambda s: s.train == train and s.station_id == station_id
                           and s.day == day))
        groups += [
            (f"this line at this station, {day} {band}",
             lambda s: s.line == line and s.station_id == station_id and s.band == band
             and s.day == day),
            (f"this line, {day} {band}",
             lambda s: s.line == line and s.band == band and s.day == day),
        ]
        # No "any time" group: late-night trains say nothing about the morning peak.
        if network:
            groups.append((f"all {network} trains, {day} {band}",
                           lambda s: s.network == network and s.band == band and s.day == day))
        return groups

    def estimate(self, station_id, line, when, train=None, network=None):
        """How late a train on `line` reaching `station_id` at local time `when` tends to
        be. train: train_key() of its trip, if known."""
        groups = [(name, sorted(s.delay for s in self.samples if keep(s)))
                  for name, keep in self._groups(station_id, line, when, train, network)]
        estimate = None
        # Build from the broadest group inward, so each is shrunk toward the next.
        for name, delays in reversed(groups):
            if not delays:
                continue
            estimate = self._make(name, delays, estimate)
        chosen = next((self._find(estimate, name) for name, delays in groups
                       if len(delays) >= self.min_samples), None)
        if chosen:
            return chosen
        most = max((len(d) for _, d in groups), default=0)
        return Estimate(False, "not enough history", most)

    @staticmethod
    def _find(estimate, name):
        while estimate and estimate.group != name:
            estimate = estimate.broader
        return estimate

    def _make(self, name, delays, broader):
        n = len(delays)
        late = {}
        for minutes in THRESHOLDS:
            k = sum(d > minutes * 60 for d in delays)
            prior = broader.late[minutes] if broader else k / n
            late[minutes] = (k + self.shrink * prior) / (n + self.shrink)
        return Estimate(True, name, n, late, delays[n // 2], delays[min(n - 1, int(n * 0.9))],
                        delays, broader, self.shrink)


def backtest(db, threshold=5, min_samples=MIN_SAMPLES):
    """Train on every day but the last, predict the last. Returns a dict of Brier
    scores (lower is better) for the model and two baselines, or None if there is
    less than two days of history."""
    days = [r[0] for r in db.execute(
        "SELECT DISTINCT service_date FROM observations ORDER BY service_date")]
    if len(days) < 2:
        return None
    test_day = days[-1]
    model = Odds(db, min_samples=min_samples, before=test_day)
    test = [s for s in Odds(db, min_samples=1).samples if s.service_date == test_day]
    if not model.samples or not test:
        return None
    base_rate = sum(s.delay > threshold * 60 for s in model.samples) / len(model.samples)
    scores = {"model": 0.0, "timetable is always right": 0.0, "network average": 0.0}
    used = 0
    for s in test:
        e = model.estimate(s.station_id, s.line, s.scheduled, s.train, s.network)
        p = e.late[threshold] if e.enough else base_rate
        used += e.enough
        outcome = 1.0 if s.delay > threshold * 60 else 0.0
        scores["model"] += (p - outcome) ** 2
        scores["timetable is always right"] += outcome
        scores["network average"] += (base_rate - outcome) ** 2
    n = len(test)
    return {"test_day": test_day, "train_days": len(days) - 1, "test_stops": n,
            "covered_by_model": used, "late_share": sum(s.delay > threshold * 60
                                                        for s in test) / n,
            **{f"brier: {k}": v / n for k, v in scores.items()}}


def main(argv=None):
    p = argparse.ArgumentParser(description="On-time odds from the collected delay history.")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("summary", help="how much usable history there is")
    st = sub.add_parser("station", help="odds for a line at a station and time")
    st.add_argument("station")
    st.add_argument("--line", required=True)
    st.add_argument("--at", default=None, help="HH:MM (default: now)")
    st.add_argument("--date", default=None, help="YYYY-MM-DD (default: today)")
    sub.add_parser("backtest", help="predict the last day from the days before it")
    args = p.parse_args(argv)

    if not history_path().exists():
        print("No history yet. Start the collector: python -m compass.collect")
        return 1
    with closing(connect()) as db:
        if args.command == "summary":
            samples = Odds(db).samples
            days = sorted({s.service_date for s in samples})
            print(f"{len(samples):,} usable stop readings over {len(days)} service day(s)")
            for (band, day), n in sorted(_count(samples).items()):
                print(f"  {day:8} {band:18} {n:>7,}")
            return 0
        if args.command == "backtest":
            result = backtest(db)
            if result is None:
                print("Backtesting needs at least two days of history. Keep the collector"
                      " running.")
                return 1
            for k, v in result.items():
                print(f"  {k}: {v:.4f}" if isinstance(v, float) else f"  {k}: {v}")
            return 0
        from .config import timetable_path
        tt = Timetable(timetable_path())
        match = tt.find_station(args.station)
        if not match:
            print(f"No station matches '{args.station}'.")
            return 1
        station = match[0][0]
        now = datetime.now(TZ)
        day = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else now.date()
        hh, mm = map(int, (args.at or now.strftime("%H:%M")).split(":"))
        when = datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ)
        e = Odds(db).estimate(station.station_id, args.line, when)
        print(f"{args.line} line at {station.name}, {day_type(when)} {band_of(when)}:")
        print(f"  {e.describe()}")
        if e.enough:
            print(f"  typical delay {e.median_delay / 60:.1f} min, 1 in 10 trips over"
                  f" {e.p90_delay / 60:.1f} min")
    return 0


def _count(samples):
    out = {}
    for s in samples:
        out[(s.band, s.day)] = out.get((s.band, s.day), 0) + 1
    return out


if __name__ == "__main__":
    sys.exit(main())
