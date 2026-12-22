"""Combine timetabled journeys with live data: is each train running, and how late?"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass
class LegStatus:
    leg: object                       # timetable.Leg
    known: bool                       # the live feed has this trip
    cancelled: bool = False
    skips_origin: bool = False
    skips_destination: bool = False
    departure_delay: int | None = None     # seconds
    arrival_delay: int | None = None

    @property
    def expected_departure(self):
        return self.leg.departs + timedelta(seconds=self.departure_delay or 0)

    @property
    def expected_arrival(self):
        return self.leg.arrives + timedelta(seconds=self.arrival_delay or 0)


def leg_status(leg, trips, timetable):
    trip = trips.get(leg.trip_id)
    if trip is None:
        return LegStatus(leg, known=False)
    origin = timetable.stop_ids(leg.from_station_id)
    destination = timetable.stop_ids(leg.to_station_id)
    return LegStatus(
        leg, known=True, cancelled=trip.cancelled,
        skips_origin=trip.skips(origin), skips_destination=trip.skips(destination),
        departure_delay=trip.delay_at(origin, leg.from_seq),
        arrival_delay=trip.delay_at(destination, leg.to_seq))


def journey_status(journey, trips, timetable, min_change=timedelta(minutes=1)):
    """Per-leg live status, plus whether a change still works with the live times."""
    legs = [leg_status(leg, trips, timetable) for leg in journey.legs]
    connections_ok = True
    for a, b, stay in zip(legs, legs[1:], journey.stays_on):
        if not stay and b.expected_departure - a.expected_arrival < min_change:
            connections_ok = False
    works = connections_ok and not any(
        s.cancelled or s.skips_origin or s.skips_destination for s in legs)
    return {"legs": legs, "connections_ok": connections_ok, "works": works,
            "expected_arrival": legs[-1].expected_arrival}


def _checks(trip, limit=3):
    """(stop_id, scheduled time) pairs from a live trip: predicted time minus delay."""
    out = []
    for u in trip.updates:
        for when, delay in ((u.departure, u.departure_delay), (u.arrival, u.arrival_delay)):
            if when is not None and delay is not None and not u.skipped:
                out.append((u.stop_id, when - timedelta(seconds=delay)))
                break
        if len(out) >= limit:
            break
    return out


def _fill_delays(trip, static_id, timetable, day):
    """Some feeds (Yarra Trams since 2025) give predicted times but no delay field: work
    the delay out as predicted minus timetabled."""
    for u in trip.updates:
        if u.skipped or (u.arrival_delay is not None or u.departure_delay is not None):
            continue
        scheduled = timetable.scheduled_at(static_id, u.stop_id, day)
        if scheduled is None:
            continue
        if u.departure is not None:
            u.departure_delay = int((u.departure - scheduled).total_seconds())
        if u.arrival is not None:
            u.arrival_delay = int((u.arrival - scheduled).total_seconds())


def link_live(trips, timetable, today=None):
    """Re-key live trips by their timetable trip ID.

    The live feed can use a newer timetable version than the downloaded file
    (e.g. '02-FKN--80-T3-4960' vs '02-FKN--1-T3-4960'). Trips are matched exactly
    first, then by line, pattern and train number, confirmed by scheduled times.
    Returns (linked, counts) where counts has 'exact', 'number' and failure reasons.
    """
    linked, counts = {}, Counter()
    for trip_id, trip in trips.items():
        try:
            day = date(int(trip.start_date[:4]), int(trip.start_date[4:6]), int(trip.start_date[6:8]))
        except (TypeError, ValueError):
            day = today or date.today()
        static_id, how = timetable.match_live_trip(trip_id, day, _checks(trip))
        counts[how] += 1
        if static_id and static_id not in linked:
            _fill_delays(trip, static_id, timetable, day)
            linked[static_id] = trip
    return linked, counts
