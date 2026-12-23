"""Fare estimates: fares by date, the Free Tram Zone, and the regional cap."""
import unittest
from datetime import date
from types import SimpleNamespace

from compass.fares import estimate, in_free_tram_zone, table_for

STOPS = {
    "fss": (-37.81827, 144.96781),      # Flinders Street Station/Swanston St
    "mc": (-37.8101, 144.96407),        # Melbourne Central Station/Swanston St
    "uni": (-37.79686, 144.96129),      # Melbourne University/Swanston St
    "boxhill": (-37.81915, 145.12162),  # Box Hill
    "geelong": (-38.14432, 144.35530),  # Geelong
    "sx": (-37.81831, 144.95250),       # Southern Cross
}


def station(stop_id):
    lat, lon = STOPS[stop_id]
    return SimpleNamespace(lat=lat, lon=lon)


def leg(a, b, network):
    return SimpleNamespace(from_station_id=a, to_station_id=b, network=network)


class Fares(unittest.TestCase):
    def test_fares_by_date(self):
        self.assertEqual(table_for(date(2026, 12, 24)).two_hour, 2.85)   # half price
        self.assertEqual(table_for(date(2027, 1, 1)).two_hour, 2.85)     # last day of it
        self.assertEqual(table_for(date(2026, 3, 2)).two_hour, 5.70)
        self.assertIsNone(table_for(date(2027, 1, 2)))                   # not published yet

    def test_free_tram_zone(self):
        self.assertTrue(in_free_tram_zone(*STOPS["fss"]))
        self.assertTrue(in_free_tram_zone(*STOPS["mc"]))
        self.assertFalse(in_free_tram_zone(*STOPS["uni"]))
        self.assertFalse(in_free_tram_zone(-37.80808, 144.96312))       # RMIT: left out

    def test_estimates(self):
        day = date(2026, 12, 24)
        self.assertEqual(estimate(day, [leg("fss", "mc", "Tram")], station)[0], "Free")
        self.assertEqual(estimate(day, [leg("fss", "uni", "Tram")], station)[0], "$2.85")
        train_then_tram = [leg("boxhill", "mc", "Metro"), leg("mc", "uni", "Tram")]
        price, why = estimate(day, train_then_tram, station)
        self.assertEqual(price, "$2.85")
        self.assertIn("half price until 1 January 2027", why)
        self.assertEqual(estimate(day, [leg("geelong", "sx", "V/Line")], station)[0],
                         "up to $5.70")
        # A train inside the zone isn't free: the zone is for trams only.
        self.assertEqual(estimate(day, [leg("fss", "mc", "Metro")], station)[0], "$2.85")
        self.assertIsNone(estimate(date(2027, 2, 1), train_then_tram, station))
