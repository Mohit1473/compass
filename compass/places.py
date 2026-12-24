"""Suburbs: "I live in Point Cook" -> the nearest train stations.

    python -m compass.places download        # every Victorian suburb, from the ABS
    python -m compass.places "Point Cook"    # nearest stations to a suburb

The suburb list is the Australian Bureau of Statistics' Suburbs and Localities
(ASGS Edition 3, 2021): one centre point for every suburb and locality in Victoria.
It is downloaded once (two requests) and saved in the repository as
compass/suburbs.csv, then used offline, so nothing a user types is sent anywhere and
a server never depends on the ABS being up. A data/suburbs.csv, if there is one, is
used instead.

Distances are straight lines from the suburb's centre to each station, so they are
given as "about N km away in a straight line", never as walking or driving distances.
"""
import csv
import difflib
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import ROOT, data_dir

ABS_LAYER = ("https://geo.abs.gov.au/arcgis/rest/services/ASGS2021/SAL/MapServer/2/query")
VICTORIA = "2"                       # ABS state code
PAGE = 2000                          # the service's maximum records per request
USER_AGENT = "Compass/0.1 (+https://github.com/Mohit1473/compass)"
SOURCE = ("Australian Bureau of Statistics, ASGS Edition 3 Suburbs and Localities (2021), "
          "CC BY 4.0")
MIN_MATCH = 0.8                      # suburb names: stricter than stations, there are 3,000


RETRY_WAITS = (10, 30, 60)    # seconds, when the ABS service is busy (HTTP 429 or 5xx)


def suburbs_path():
    """Where the suburbs are read from: data/suburbs.csv if present, else the saved copy."""
    local = data_dir() / "suburbs.csv"
    return local if local.exists() else saved_path()


def saved_path():
    return ROOT / "compass" / "suburbs.csv"


def split_name(sal_name):
    """'Richmond (Vic.)' -> ('Richmond', ''); 'Ascot (Ballarat - Vic.)' -> ('Ascot', 'Ballarat')."""
    m = re.fullmatch(r"(.*?)\s*\((.*)\)", sal_name.strip())
    if not m:
        return sal_name.strip(), ""
    area = re.sub(r"\s*-?\s*Vic\.?$", "", m[2]).strip()
    return m[1].strip(), area


def _http(url, sleep=time.sleep, say=print):
    """GET a JSON page, waiting and trying again a few times when the service is busy."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for wait in RETRY_WAITS + (None,):
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # nosec B310  # reviewed
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if wait is None or not (e.code == 429 or 500 <= e.code < 600):
                raise
            say(f"The ABS service is busy (HTTP {e.code}); trying again in {wait} s...")
            sleep(wait)


def download(fetch=None, sleep=time.sleep):
    """Every Victorian suburb and locality as [(name, area, lat, lon)], from the ABS."""
    fetch = fetch or _http
    rows, offset = [], 0
    while True:
        query = urllib.parse.urlencode({
            "where": f"state_code_2021='{VICTORIA}'", "outFields": "sal_name_2021",
            "returnGeometry": "true", "outSR": "4326", "orderByFields": "objectid",
            "resultOffset": offset, "resultRecordCount": PAGE, "f": "json"})
        page = fetch(f"{ABS_LAYER}?{query}")
        if "error" in page:
            raise RuntimeError(f"the ABS service said: {page['error'].get('message', 'error')}")
        features = page.get("features") or []
        for f in features:
            geom = f.get("geometry") or {}
            points = geom.get("points") or ([[geom["x"], geom["y"]]] if "x" in geom else [])
            name = (f.get("attributes") or {}).get("sal_name_2021")
            if not points or not name:
                continue
            lon, lat = points[0]
            if not (-39.5 < lat < -33.5 and 140.5 < lon < 150.5):
                continue                  # not in Victoria: skip rather than mislead
            suburb, area = split_name(name)
            rows.append((suburb, area, round(lat, 5), round(lon, 5)))
        if not features or not page.get("exceededTransferLimit"):
            break
        offset += len(features)
        sleep(1)                          # be gentle with a free public service
    return rows


def save(rows, path=None):
    path = path or suburbs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["suburb", "area", "lat", "lon"])
        w.writerows(sorted(rows))
    return path


def _norm(text):
    text = re.sub(r"[^a-z0-9 ]", " ", text.lower())
    text = re.sub(r"\b(mt)\b", "mount", text)
    text = re.sub(r"\b(st)\b", "saint", text)       # St Albans, St Kilda
    return re.sub(r"\s+", " ", text).strip()


def km_between(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


class Suburbs:
    def __init__(self, path=None):
        self.rows = []
        with open(path or suburbs_path(), newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                self.rows.append((r["suburb"], r["area"], float(r["lat"]), float(r["lon"])))
        self._by_norm = {}
        for row in self.rows:
            self._by_norm.setdefault(_norm(row[0]), []).append(row)

    def find(self, text):
        """[(suburb, area, lat, lon)] for what the user typed: exact name first (a name
        used by two towns returns both), else the closest spelling. [] if nothing is close."""
        key = _norm(re.sub(r",?\s*(vic|victoria)\.?$", "", text.strip(), flags=re.I))
        if not key:
            return []
        if key in self._by_norm:
            return self._by_norm[key]
        close = difflib.get_close_matches(key, self._by_norm, n=1, cutoff=MIN_MATCH)
        return self._by_norm[close[0]] if close else []

    def suggest(self, text, limit=6):
        """Suburb names for a search box, as someone types: names starting with the
        text first, then names with a word starting with it. [(suburb, area)]."""
        key = _norm(text)
        if len(key) < 2:
            return []
        found = []
        for norm, rows in self._by_norm.items():
            if norm.startswith(key):
                rank = 2
            elif any(w.startswith(key) for w in norm.split()):
                rank = 1
            else:
                continue
            found.extend((rank, r[0], r[1]) for r in rows)
        found.sort(key=lambda f: (-f[0], len(f[1]), f[1], f[2]))
        return [(name, area) for _, name, area in found[:limit]]

    @staticmethod
    def nearest_stations(timetable, lat, lon, n=3, mode="train"):
        """[(Station, km)] nearest first, straight-line distance; train stations, or tram
        stops with mode="tram"."""
        ranked = sorted(((s, km_between(lat, lon, s.lat, s.lon)) for s in timetable.stations
                         if getattr(s, "mode", "train") == mode), key=lambda x: x[1])
        return ranked[:n]


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["download"]:
        print("Downloading Victoria's suburbs from the Australian Bureau of Statistics...")
        rows = download()
        path = save(rows, saved_path())
        print(f"Saved {len(rows):,} suburbs and localities to {path}")
        print(f"Source: {SOURCE}\nCommit it with the code: git add compass/suburbs.csv")
        return 0
    if not argv:
        print(__doc__)
        return 2
    if not suburbs_path().exists():
        print("No suburb list yet: run python -m compass.places download")
        return 1
    from .config import timetable_path
    from .timetable import Timetable
    tt = Timetable(timetable_path())
    try:
        found = Suburbs().find(" ".join(argv))
        if not found:
            print(f"'{' '.join(argv)}' isn't a Victorian suburb or locality I know.")
            return 1
        for suburb, area, lat, lon in found:
            print(f"{suburb}{f' (near {area})' if area else ''}: nearest stations")
            for station, km in Suburbs.nearest_stations(tt, lat, lon):
                print(f"  {station.name}, about {km:.1f} km away in a straight line"
                      f" ({', '.join(tt.lines_at(station.station_id)[:4])})")
    finally:
        tt.db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
