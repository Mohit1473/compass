"""What a trip costs on myki, as an estimate for the trip card.

Victoria's fares change often, so they are kept here by date, from the official pages
(transport.vic.gov.au): a date with no published fare gets no price, never a guess.
The estimate is a full-fare myki 2-hour fare. Trips inside the Free Tram Zone are
free; regional trips are capped at the daily fare. Concessions (half), under-18s
(free with a Youth myki) and Early Bird (free metro trains before 7:15 on weekdays)
are described, not worked out.
"""
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FareTable:
    first_day: date
    last_day: date
    two_hour: float          # full-fare myki Money 2-hour fare, Zone 1+2
    daily: float             # full-fare weekday daily cap (also the regional cap)
    weekend: float           # the same cap on Saturdays, Sundays and public holidays
    note: str = ""


FARES = (
    # Half price for everyone, Monday 1 June 2026 until 1 January 2027.
    FareTable(date(2026, 6, 1), date(2027, 1, 1), 2.85, 5.70, 4.00,
              "half price until 1 January 2027"),
    FareTable(date(2026, 1, 1), date(2026, 5, 31), 5.70, 11.40, 8.00),
    # The 2027 caps are from transport.vic.gov.au's "Annual fare change". It doesn't give
    # the 2-hour fare: this is half the weekday cap, as in every table before it.
    FareTable(date(2027, 1, 2), date(2027, 12, 31), 5.80, 11.60, 8.40),
)

# The Free Tram Zone, drawn just outside its edge stops (the CBD between Flinders,
# Spring, La Trobe and Spencer Streets, Queen Victoria Market on Elizabeth St, and
# Docklands along Harbour Esplanade). Where unsure, a stop is left outside, so a trip
# is only ever called free when it is.
FREE_TRAM_ZONE = (
    (-37.8213, 144.9556),    # Spencer St/Flinders St (Batman Park, south of it, is out)
    (-37.8200, 144.9600),    # along Flinders St, just south of its stops
    (-37.8190, 144.9680),    # Flinders Street Station/Swanston St
    (-37.8172, 144.9710),
    (-37.8159, 144.9748),    # Spring St/Flinders St
    (-37.8112, 144.9731),    # Spring St/Bourke St
    (-37.8082, 144.9679),    # Exhibition St/La Trobe St
    (-37.8091, 144.9643),    # La Trobe St at Swanston St (RMIT, north of it, is out)
    (-37.8085, 144.9615),
    (-37.8063, 144.9605),    # Queen Victoria Market/Elizabeth St
    (-37.8076, 144.9580),
    (-37.8125, 144.9520),    # Spencer St/La Trobe St
    (-37.8131, 144.9505),    # La Trobe St/Spencer St
    (-37.8141, 144.9442),    # Central Pier/Harbour Esp
    (-37.8187, 144.9452),
    (-37.8218, 144.9474),    # Docklands Park/Harbour Esp
    (-37.8222, 144.9520),
)
REGIONAL_KM = 40             # V/Line stations further than this from the city are regional
CITY = (-37.8183, 144.9671)  # Flinders Street


def table_for(day):
    return next((t for t in FARES if t.first_day <= day <= t.last_day), None)


def in_free_tram_zone(lat, lon):
    """Ray casting: whether a point is inside the zone's outline."""
    inside, points = False, FREE_TRAM_ZONE
    for (y1, x1), (y2, x2) in zip(points, points[1:] + points[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _km(a, b):
    from .timetable import metres_between
    return metres_between(a[0], a[1], b[0], b[1]) / 1000


def estimate(day, legs, station):
    """(price text, explanation) for a trip on `day` made of timetable legs, or None
    when that day's fares aren't known. `station(id)` gives a stop's location."""
    table = table_for(day)
    if table is None or not legs:
        return None
    stops = [station(i) for leg in legs for i in (leg.from_station_id, leg.to_station_id)]
    if any(s is None for s in stops):
        return None
    suffix = f", {table.note}" if table.note else ""
    if all(leg.network == "Tram" for leg in legs) and all(
            in_free_tram_zone(s.lat, s.lon) for s in stops):
        return "Free", "free: the whole trip is in the Free Tram Zone, no myki needed"
    regional = any(leg.network == "V/Line" for leg in legs) and any(
        _km((s.lat, s.lon), CITY) > REGIONAL_KM for s in stops)
    if regional:
        weekend = day.weekday() >= 5          # public holidays aren't worked out
        cap = table.weekend if weekend else table.daily
        return (f"up to ${cap:.2f}",
                f"full-fare myki estimate: regional fares are capped at the "
                f"{'weekend ' if weekend else ''}daily fare of ${cap:.2f}{suffix}; "
                "concession half")
    return (f"${table.two_hour:.2f}",
            f"full-fare myki 2-hour fare{suffix}; concession half, under-18s free with a "
            "Youth myki, and metro trains before 7:15 on weekdays are free")
