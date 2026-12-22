"""A tiny made-up GTFS network for tests.

    Alpha -- Bravo -- Central            (Red line: Alpha to Central)
                       Central -- Delta  (Blue line: Central to Delta)
    Echo -- Central                      (Green line, a through train that becomes
                                          Purple at Central under a new trip number)

Weekday and weekend services, a trip past midnight, a public-holiday removal and a
replacement bus.
"""
import csv
import io
import zipfile

HOLIDAY = "20261225"


def _csv(rows):
    out = io.StringIO()
    w = csv.writer(out)
    for r in rows:
        w.writerow(r)
    return "\ufeff" + out.getvalue()     # GTFS files often start with a BOM


def stations():
    return [("vic:rail:ALP", "Alpha Railway Station"), ("vic:rail:BRA", "Bravo Railway Station"),
            ("vic:rail:CEN", "Central Railway Station"), ("vic:rail:DEL", "Delta Railway Station"),
            ("vic:rail:ECH", "Echo Railway Station"), ("vic:rail:FOX", "Foxtrot Railway Station")]


def build_zip(path, ptv_ids=False):
    """ptv_ids adds trips with real-style IDs (02-LINE--VERSION-PATTERN-NUMBER)."""
    stops = [["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station",
              "platform_code"]]
    for i, (sid, name) in enumerate(stations()):
        stops.append([sid, name, -37.8 - i / 100, 144.9 + i / 100, "1", "", ""])
        short = name.replace(" Railway", "")
        stops.append([f"{sid[-3:]}1", short, -37.8, 144.9, "", sid, "1"])
        stops.append([f"{sid[-3:]}2", short, -37.8, 144.9, "", sid, "2"])
    stops.append(["NODE1", "Decision point", -37.8, 144.9, "3", "vic:rail:CEN", ""])
    routes = [["route_id", "agency_id", "route_short_name", "route_long_name", "route_type",
               "route_color", "route_text_color"],
              ["R:RED:", "", "Red", "Red Line", "400", "FF0000", "FFFFFF"],
              ["R:BLU:", "", "Blue", "Blue Line", "400", "0000FF", "FFFFFF"],
              ["R:GRN:", "", "Green", "Green Line", "400", "00FF00", "FFFFFF"],
              ["R:PUR:", "", "Purple", "Purple Line", "400", "800080", "FFFFFF"],
              ["R:RED-R:", "", "Replacement Bus", "Red Line", "400", "FE5000", "FFFFFF"]]
    calendar = [["service_id", "monday", "tuesday", "wednesday", "thursday", "friday",
                 "saturday", "sunday", "start_date", "end_date"],
                ["WD", "1", "1", "1", "1", "1", "0", "0", "20261201", "20270301"],
                ["WE", "0", "0", "0", "0", "0", "1", "1", "20261201", "20270301"]]
    calendar_dates = [["service_id", "date", "exception_type"],
                      ["WD", HOLIDAY, "2"], ["WE", HOLIDAY, "1"]]
    trips = [["route_id", "service_id", "trip_id", "shape_id", "trip_headsign", "direction_id",
              "block_id"]]
    times = [["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence",
              "stop_headsign", "pickup_type", "drop_off_type", "shape_dist_traveled"]]

    def trip(route, service, trip_id, headsign, calls, block=""):
        trips.append([route, service, trip_id, "", headsign, "0", block])
        for seq, (stop, t) in enumerate(calls, 1):
            times.append([trip_id, t, t, stop, seq, "", "0", "0", ""])

    # Red: Alpha 08:00 -> Bravo 08:10 -> Central 08:20, every 30 min on weekdays
    for n, h in enumerate(["07:30", "08:00", "08:30", "09:00"]):
        hh, mm = map(int, h.split(":"))

        def t(add, hh=hh, mm=mm):
            total = hh * 60 + mm + add
            return f"{total // 60:02d}:{total % 60:02d}:00"
        trip("R:RED:", "WD", f"RED-WD-{n}", "Central", [("ALP1", t(0)), ("BRA1", t(10)),
                                                         ("CEN1", t(20))])
    # Weekend Red: one trip
    trip("R:RED:", "WE", "RED-WE-0", "Central", [("ALP1", "09:00:00"), ("BRA1", "09:10:00"),
                                                  ("CEN1", "09:20:00")])
    # A late-night Red trip that runs past midnight (belongs to the day before)
    trip("R:RED:", "WD", "RED-WD-LATE", "Central", [("ALP1", "24:30:00"), ("BRA1", "24:40:00"),
                                                     ("CEN1", "24:50:00")])
    # Blue: Central -> Delta, leaves 08:25 and 08:55 (weekdays)
    trip("R:BLU:", "WD", "BLU-WD-0", "Delta", [("CEN2", "08:25:00"), ("DEL1", "08:40:00")])
    trip("R:BLU:", "WD", "BLU-WD-1", "Delta", [("CEN2", "08:55:00"), ("DEL1", "09:10:00")])
    # Green ends at Central 08:15; the same train continues as Purple at 08:15 to Foxtrot
    trip("R:GRN:", "WD", "GRN-WD-0", "Foxtrot", [("ECH1", "08:00:00"), ("CEN1", "08:15:00")],
         block="B1")
    trip("R:PUR:", "WD", "PUR-WD-0", "Foxtrot", [("CEN1", "08:15:00"), ("FOX1", "08:30:00")],
         block="B1")
    # Replacement bus Alpha -> Central (weekdays)
    trip("R:RED-R:", "WD", "BUS-WD-0", "Central", [("ALP2", "08:05:00"), ("CEN2", "08:45:00")])

    if ptv_ids:
        # Same train number on weekdays and weekends: only the day picks one.
        trip("R:RED:", "WD", "02-RED--1-WD-7001", "Bravo", [("ALP1", "10:00:00"), ("BRA1", "10:10:00")])
        trip("R:RED:", "WE", "02-RED--1-WE-7001", "Bravo", [("ALP1", "11:00:00"), ("BRA1", "11:10:00")])
        # Same number and pattern in two versions: only the times pick one.
        trip("R:RED:", "WD", "02-RED--1-WD-7002", "Bravo", [("ALP1", "12:00:00"), ("BRA1", "12:10:00")])
        trip("R:RED:", "WD", "02-RED--2-WD-7002", "Bravo", [("ALP1", "12:30:00"), ("BRA1", "12:40:00")])

    with zipfile.ZipFile(path, "w") as z:
        for name, rows in [("stops.txt", stops), ("routes.txt", routes), ("trips.txt", trips),
                           ("stop_times.txt", times), ("calendar.txt", calendar),
                           ("calendar_dates.txt", calendar_dates)]:
            z.writestr(name, _csv(rows))
    return path


def build_vline_zip(path):
    """A tiny V/Line feed that shares Central with the Metro fixture.

    Golf -- Central (V/Line, weekdays) and Central -- Hotel. Its weekday service is
    deliberately called "WD", like Metro's, but runs on Saturdays only, so a build
    that mixed up the two calendars would show it on the wrong days. V/Line
    publishes no block IDs, so nothing here is "the same train continuing".
    """
    stops = [["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"],
             ["vic:rail:GOL", "Golf Railway Station", -38.0, 144.0, "1", ""],
             ["vic:rail:CEN", "Central Railway Station", -37.8, 144.9, "1", ""],
             ["vic:rail:HOT", "Hotel Railway Station (Hotel)", -37.5, 145.5, "1", ""],
             ["GOL1", "Golf Station", -38.0, 144.0, "", "vic:rail:GOL"],
             ["CENV", "Central Station", -37.8, 144.9, "", "vic:rail:CEN"],
             ["HOT1", "Hotel Station", -37.5, 145.5, "", "vic:rail:HOT"]]
    routes = [["route_id", "agency_id", "route_short_name", "route_long_name", "route_type",
               "route_color", "route_text_color"],
              ["aus:vic:vic-01-GOL:", "", "Golf", "Golf - Melbourne", "2", "8F1A95", "FFFFFF"],
              ["aus:vic:vic-01-HOT:", "", "Hotel", "Hotel - Melbourne", "2", "8F1A95", "FFFFFF"]]
    calendar = [["service_id", "monday", "tuesday", "wednesday", "thursday", "friday",
                 "saturday", "sunday", "start_date", "end_date"],
                ["V1", "1", "1", "1", "1", "1", "0", "0", "20261201", "20270301"],
                ["WD", "0", "0", "0", "0", "0", "1", "0", "20261201", "20270301"]]
    calendar_dates = [["service_id", "date", "exception_type"]]
    trips = [["route_id", "service_id", "trip_id", "shape_id", "trip_headsign", "direction_id",
              "block_id"]]
    times = [["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"]]

    def trip(route, service, trip_id, headsign, calls):
        trips.append([route, service, trip_id, "", headsign, "1", ""])
        for seq, (stop, t) in enumerate(calls, 1):
            times.append([trip_id, t, t, stop, seq])

    # Arrives Central 08:21: the 08:25 Metro to Delta is too soon for a 5-minute
    # change between networks, so Golf -> Delta should use the 08:55.
    trip("aus:vic:vic-01-GOL:", "V1", "01-GOL--1-V1-0001", "Central",
         [("GOL1", "07:50:00"), ("CENV", "08:21:00")])
    # Ends at Central 09:00; another V/Line trip starts there at 09:02. No block IDs,
    # so this is a 2-minute change, not the same train.
    trip("aus:vic:vic-01-GOL:", "V1", "01-GOL--1-V1-0002", "Central",
         [("GOL1", "08:30:00"), ("CENV", "09:00:00")])
    trip("aus:vic:vic-01-HOT:", "V1", "01-HOT--1-V1-0003", "Hotel",
         [("CENV", "09:02:00"), ("HOT1", "09:40:00")])
    # Saturday only, under the clashing service name "WD".
    trip("aus:vic:vic-01-GOL:", "WD", "01-GOL--1-WD-0004", "Central",
         [("GOL1", "10:00:00"), ("CENV", "10:30:00")])

    with zipfile.ZipFile(path, "w") as z:
        for name, rows in [("stops.txt", stops), ("routes.txt", routes), ("trips.txt", trips),
                           ("stop_times.txt", times), ("calendar.txt", calendar),
                           ("calendar_dates.txt", calendar_dates)]:
            z.writestr(name, _csv(rows))
    return path


def build_tram_zip(path, parents=False):
    """A tiny tram feed in PTV's tram style: no parent stations (each side of the road
    is its own stop, sharing a name), no block IDs, and one service per day with every
    trip repeated, as Yarra Trams publishes it.

    Route 1: Uni/Main St #5 -- Main St/Side St #3 -- Central Station/Main St #1, the
    last a short walk from Central railway station. Monday 21 and Tuesday 22 December
    run identical trips (stored once); Monday 14 is in the past for since=15 December;
    Wednesday 23 runs a minute later, so it is kept separately.

    With parents=True, Uni/Main St #5 has a parent stop named number-first, as PTV's
    newer feeds do for city stops: "5-Uni/Main St".
    """
    stops = [["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"],
             ["T5a", "Uni/Main St #5", -37.85, 144.95, "", ""],
             ["T5b", "Uni/Main St #5", -37.8501, 144.9501, "", ""],
             ["T3a", "Main St/Side St #3", -37.835, 144.935, "", ""],
             ["T3b", "Main St/Side St #3", -37.8351, 144.9351, "", ""],
             ["T1a", "Central Station/Main St #1", -37.8205, 144.9205, "", ""],
             ["T1b", "Central Station/Main St #1", -37.8206, 144.9206, "", ""]]
    if parents:
        stops.append(["P5", "5-Uni/Main St", -37.85005, 144.95005, "1", ""])
        for row in stops[1:3]:
            row[5] = "P5"
    routes = [["route_id", "agency_id", "route_short_name", "route_long_name", "route_type",
               "route_color", "route_text_color"],
              ["aus:vic:vic-03-1:", "", "1", "Uni - Central", "0", "B5BD00", "000000"]]
    calendar = [["service_id", "monday", "tuesday", "wednesday", "thursday", "friday",
                 "saturday", "sunday", "start_date", "end_date"]]
    calendar_dates = [["service_id", "date", "exception_type"]]
    trips = [["route_id", "service_id", "trip_id", "shape_id", "trip_headsign", "direction_id",
              "block_id"]]
    times = [["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"]]
    for service, day, start in (("D3", "20261214", 0), ("D1", "20261221", 0),
                                ("D2", "20261222", 0), ("D4", "20261223", 1)):
        calendar.append([service, "0", "0", "0", "0", "0", "0", "0", day, day])
        calendar_dates.append([service, day, "1"])
        for n, (h, m) in enumerate(((8, 0), (8, 20))):
            trip_id = f"03-1--1-{service}-{n}"
            trips.append(["aus:vic:vic-03-1:", service, trip_id, "", "Central", "0", ""])
            for seq, (stop, add) in enumerate((("T5a", 0), ("T3a", 5), ("T1a", 10)), 1):
                t = h * 60 + m + start + add
                times.append([trip_id, f"{t // 60:02d}:{t % 60:02d}:00",
                              f"{t // 60:02d}:{t % 60:02d}:00", stop, seq])
    with zipfile.ZipFile(path, "w") as z:
        for name, rows in [("stops.txt", stops), ("routes.txt", routes), ("trips.txt", trips),
                           ("stop_times.txt", times), ("calendar.txt", calendar),
                           ("calendar_dates.txt", calendar_dates)]:
            z.writestr(name, _csv(rows))
    return path
