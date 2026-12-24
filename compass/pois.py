"""Day out: places to visit near a station, from OpenStreetMap.

    python -m compass.pois download        # once per build: places near every stop
    python -m compass.pois "Williamstown"  # what's a short walk from a station

The places are OpenStreetMap's named museums, galleries, attractions, lookouts, zoos,
beaches, parks, gardens, markets and historic sites (© OpenStreetMap contributors,
ODbL). One request to the public Overpass API, run by hand when the timetable is refreshed
(the public server is for people, not automated builds), saved to compass/pois.tsv
in the repository and then used offline, so nothing a visitor types is sent anywhere.
A data/pois.tsv, if there is one, is used instead (for trying out a new download).

Only facts from the map are shown: the name, the kind of place, whether OpenStreetMap
says it charges entry, and its opening hours when they're written in a form read
here for certain (otherwise none are given). Walk times are Compass's estimate, the
same rule as walks between stops: the straight line x 1.3, at 1.2 m/s, plus a minute.
"""
import csv
import math
import time
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from .config import ROOT, data_dir

OVERPASS = "https://overpass-api.de/api/interpreter"
RETRY_WAITS = (30, 90, 180)       # seconds, when the public server is busy
USER_AGENT = "Compass/0.1 (+https://github.com/Mohit1473/compass)"
SOURCE = "OpenStreetMap contributors (ODbL)"
KEEP_METRES = 2200        # places further than this from every stop aren't saved (a
                          # full day's 30-minute walk)...
FAR_KEEP_METRES = 4000    # ...except sights (not plain parks), kept for "Further afield"
FAR_METRES = 4000         # Further afield: sights this far from where you arrive
FAR_MOST = 4
PARKS_MOST = 2            # named parks and gardens listed; small reserves only if none
# How long you're staying -> how far to walk (about 12, 20 or 30 minutes), how many
# places to list, how many parks, whether to add Further afield, and the hours there.
STAYS = {"2h": {"words": "2 hours", "metres": 800, "other": 600, "most": 7, "parks": 1,
                "food": 2, "further": False, "hours": 2},
         "half": {"words": "half a day", "metres": 1100, "other": 800,
                  "most": 11, "parks": 2, "food": 3, "further": True, "hours": 4},
         "full": {"words": "a full day", "metres": 2200, "other": 1200, "most": 16, "parks": 3,
                  "food": 4, "further": True, "hours": 7}}
FEW = 3                   # fewer worthwhile places than this: suggest somewhere else
NEAR_METRES = 1100        # a Day out lists places this close to where you arrive...
NEAR_OTHER_METRES = 800   # ...or this close to a station nearby
PER_GROUP = 4
MOST = 12
WALK_DETOUR, WALK_SPEED, WALK_EXTRA = 1.3, 1.2, 60     # the timetable's walk rule

# (group, its title) in the order a Day out lists them, and how each OSM tag maps in.
GROUPS = [("water", "By the water"), ("see", "Things to see"),
          ("museum", "Museums and galleries"), ("todo", "Things to do"),
          ("park", "Parks and gardens"), ("market", "Shopping and markets"),
          ("food", "Food and drink")]
KINDS = {
    ("natural", "beach"): ("water", "Beach"), ("leisure", "beach_resort"): ("water", "Beach"),
    ("tourism", "attraction"): ("see", "Attraction"), ("tourism", "viewpoint"): ("see", "Lookout"),
    ("tourism", "zoo"): ("see", "Zoo"), ("tourism", "aquarium"): ("see", "Aquarium"),
    ("tourism", "theme_park"): ("see", "Theme park"),
    ("historic", "ship"): ("see", "Historic ship"), ("historic", "fort"): ("see", "Fort"),
    ("historic", "castle"): ("see", "Historic castle"),
    ("historic", "ruins"): ("see", "Ruins"),
    ("tourism", "museum"): ("museum", "Museum"), ("tourism", "gallery"): ("museum", "Gallery"),
    ("leisure", "park"): ("park", "Park"), ("leisure", "garden"): ("park", "Garden"),
    ("leisure", "nature_reserve"): ("park", "Nature reserve"),
    ("amenity", "marketplace"): ("market", "Market"),
    ("shop", "mall"): ("market", "Shopping centre"),
    ("amenity", "cinema"): ("todo", "Cinema"), ("amenity", "theatre"): ("todo", "Theatre"),
    ("amenity", "arts_centre"): ("todo", "Arts centre"), ("amenity", "library"): ("todo", "Library"),
    ("leisure", "water_park"): ("todo", "Water park"),
    ("leisure", "swimming_pool"): ("todo", "Swimming pool"),
    ("leisure", "bowling_alley"): ("todo", "Bowling"), ("leisure", "ice_rink"): ("todo", "Ice rink"),
    ("leisure", "stadium"): ("todo", "Stadium"), ("leisure", "playground"): ("todo", "Playground"),
    ("amenity", "cafe"): ("food", "Café"), ("amenity", "restaurant"): ("food", "Restaurant"),
}
# Kinds that every suburb has plenty of: kept only near a stop, and not counted as a
# reason for a day out on their own.
EVERYWHERE = ("Park", "Playground", "Café", "Restaurant")
NEAR_ONLY = ("Playground", "Café", "Restaurant")
TODO_FIRST = ("Cinema", "Water park", "Bowling", "Ice rink", "Theatre", "Arts centre",
              "Stadium", "Swimming pool", "Library", "Playground")
TAGS = ("tourism", "historic", "natural", "shop", "amenity", "leisure")   # first match wins
FIELDS = ("name", "group", "kind", "lat", "lon", "hours", "fee")


def pois_path():
    """Where the places are read from: data/pois.tsv if present, else the saved copy."""
    local = data_dir() / "pois.tsv"
    return local if local.exists() else saved_path()


def saved_path():
    return ROOT / "compass" / "pois.tsv"


def query(south, west, north, east):
    """The Overpass query: named places of the kinds above in a box, as tab-separated text
    (a centre point for areas)."""
    box = f"{south:.4f},{west:.4f},{north:.4f},{east:.4f}"
    wanted = {}
    for (tag, value) in KINDS:
        wanted.setdefault(tag, []).append(value)
    parts = "".join(f'nwr["{tag}"~"^({"|".join(sorted(values))})$"]["name"]({box});'
                    for tag, values in sorted(wanted.items()))
    return ('[out:csv(::lat,::lon,name,tourism,historic,natural,shop,amenity,leisure,'
            'opening_hours,fee,access;true;"\\t")][timeout:240];'
            f"({parts});out center;")


def metres_between(lat1, lon1, lat2, lon2):
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return 6_371_000 * math.hypot(x, y)


def walk_minutes(metres):
    return max(1, round((metres * WALK_DETOUR / WALK_SPEED + WALK_EXTRA) / 60))


class _Grid:
    """Points in ~1 km cells, for "what's near here" without checking everything."""
    CELL = 100                   # cells per degree

    def __init__(self, items, at):
        self.cells = {}
        for item in items:
            lat, lon = at(item)
            self.cells.setdefault((int(lat * self.CELL // 1), int(lon * self.CELL // 1)),
                                  []).append(item)

    def near(self, lat, lon, cells=2):
        cy, cx = int(lat * self.CELL // 1), int(lon * self.CELL // 1)
        for dy in range(-cells, cells + 1):
            for dx in range(-cells, cells + 1):
                yield from self.cells.get((cy + dy, cx + dx), [])


def parse(text, stops):
    """Overpass's tab-separated reply -> [{field: value}] for places within KEEP_METRES
    of a stop ([(lat, lon)]), one row per name and kind (a park mapped twice is one)."""
    rows = list(csv.reader(text.splitlines(), delimiter="\t"))
    if not rows or rows[0][:3] != ["@lat", "@lon", "name"]:
        raise ValueError("unexpected reply from Overpass")
    head = rows[0]
    grid = _Grid(stops, lambda s: s)
    out, seen = [], set()
    for row in rows[1:]:
        r = dict(zip(head, row))
        try:
            lat, lon = float(r["@lat"]), float(r["@lon"])
        except (KeyError, ValueError):
            continue
        name = " ".join(r.get("name", "").split())
        if not name or r.get("access") in ("private", "no"):
            continue
        kind = next((KINDS[(t, r[t])] for t in TAGS if (t, r.get(t)) in KINDS), None)
        if kind is None:
            continue
        keep = (NEAR_METRES if kind[1] in NEAR_ONLY else
                KEEP_METRES if kind[1] == "Park" else FAR_KEEP_METRES)
        if not any(metres_between(lat, lon, a, b) <= keep
                   for a, b in grid.near(lat, lon, cells=2 if keep == NEAR_METRES else
                                         3 if keep == KEEP_METRES else 4)):
            continue
        key = (name.lower(), kind)
        if key in seen:
            continue
        seen.add(key)
        fee = r.get("fee", "").strip().lower()
        out.append({"name": name, "group": kind[0], "kind": kind[1],
                    "lat": f"{lat:.5f}", "lon": f"{lon:.5f}",
                    "hours": " ".join(r.get("opening_hours", "").split())[:120],
                    "fee": "yes" if fee == "yes" else "no" if fee == "no" else ""})
    return out


def _post(body):
    req = urllib.request.Request(OVERPASS, data=body.encode(), headers={
        "User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=240) as resp:  # nosec B310  # reviewed
        return resp.read().decode("utf-8")


def download(stops, fetch=None, sleep=time.sleep, say=print):
    """Places near the stops [(lat, lon)], from Overpass. When it's busy (HTTP 429 or
    502-504) it waits and tries again, a few times."""
    lats, lons = [s[0] for s in stops], [s[1] for s in stops]
    pad = 0.02
    body = urllib.parse.urlencode({"data": query(min(lats) - pad, min(lons) - pad,
                                                 max(lats) + pad, max(lons) + pad)})
    fetch = fetch or _post
    for wait in RETRY_WAITS + (None,):
        try:
            return parse(fetch(body), stops)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 502, 503, 504) or wait is None:
                raise
            say(f"The Overpass server is busy (HTTP {e.code}); trying again in {wait} s...")
            sleep(wait)


def save(rows, path=None):
    path = path or saved_path()
    tmp = path.with_suffix(".part")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, FIELDS, delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)
    return path


# -- opening hours: only the simple forms, read for certain
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_TIME = r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})"
_DAY = r"(Mo|Tu|We|Th|Fr|Sa|Su)(?:\[(-?[1-5])\])?(?:-(Mo|Tu|We|Th|Fr|Sa|Su))?"


def _days(spec):
    """'Mo-Fr,Su[2]' -> [(weekday, nth or None)], or None if it isn't that simple."""
    out = []
    for part in spec.split(","):
        m = re.fullmatch(_DAY, part.strip())
        if not m:
            return None
        a, nth, b = m.groups()
        if nth and b:
            return None
        i, j = DAYS.index(a), DAYS.index(b or a)
        span = list(range(i, j + 1)) if i <= j else list(range(i, 7)) + list(range(0, j + 1))
        out += [(d, int(nth) if nth else None) for d in span]
    return out


def _applies(days, day):
    for weekday, nth in days:
        if weekday != day.weekday():
            continue
        if nth is None:
            return True
        if nth > 0 and (day.day - 1) // 7 + 1 == nth:
            return True
        if nth < 0 and (day + timedelta(days=7 * -nth)).month != day.month \
                and (day + timedelta(days=7 * (-nth - 1))).month == day.month:
            return True
    return False


def _clock(h, m):
    h, m = int(h), int(m)
    suffix = "am" if h % 24 < 12 else "pm"
    h12 = h % 12 or 12
    return f"{h12}{f':{m:02d}' if m else ''} {suffix}"


def hours_on(hours, day):
    """What OpenStreetMap's opening_hours says for a date: ("open", "9 am–5 pm"),
    ("closed", None), or None when it's empty or not a form read here for certain
    (public holidays, months, sunrise...). Later rules override earlier ones, as in
    OpenStreetMap."""
    text = (hours or "").strip()
    if not text:
        return None
    if text == "24/7":
        return ("open", "all day")
    answer = None
    for rule in [r.strip() for r in text.split(";") if r.strip()]:
        m = re.fullmatch(r"([A-Za-z0-9\[\]\-, ]+?)\s+(\d.*|off|closed)", rule)
        if not m:
            return None
        days = _days(m[1])
        if days is None:
            return None
        spans = m[2].strip()
        if spans in ("off", "closed"):
            times = None
        else:
            parts = [re.fullmatch(_TIME, t.strip()) for t in spans.split(",")]
            if not all(parts):
                return None
            times = ", ".join(f"{_clock(p[1], p[2])}–{_clock(p[3], p[4])}" for p in parts)
        if _applies(days, day):
            answer = ("open", times) if times else ("closed", None)
    return answer or ("closed", None)


NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
ORDINALS = {1: "1st", 2: "2nd", 3: "3rd", 4: "4th", 5: "5th", -1: "last"}


def _monthly(hours):
    """'Su[2] 09:00-14:00' -> 'the 2nd Sunday of the month, 9 am–2 pm' (a single rule
    on one weekday of the month), else None."""
    m = re.fullmatch(_DAY + r"\s+" + _TIME, (hours or "").strip())
    if not m or not m[2] or m[3]:
        return None
    return (f"the {ORDINALS[int(m[2])]} {NAMES[DAYS.index(m[1])]} of the month, "
            f"{_clock(m[4], m[5])}–{_clock(m[6], m[7])}")


def hours_words(hours, day):
    """A short phrase for the list, or '' when the hours can't be read for certain."""
    found = hours_on(hours, day)
    if found is None:
        return ""
    monthly = _monthly(hours)
    if found[0] == "closed":
        if monthly:
            return f"open {monthly}"            # a market: not on this day
        return f"closed on {day.strftime('%A')}s"
    if monthly:
        return f"open {found[1]} (the {monthly.split(' of the month')[0][4:]} of the month)"
    return f"open {found[1]}"


def _reserve(place):
    """A small park named "... Reserve" (Macarthur Street Reserve), not a nature reserve."""
    return place["kind"] == "Park" and "reserve" in place["name"].lower()


FAR_FIRST = ("Zoo", "Theme park", "Aquarium", "Museum", "Gallery")


def _far_rank(place):
    if place["kind"] in FAR_FIRST:
        return 0
    if place["kind"] == "Garden" and "botanic" in place["name"].lower():
        return 0
    if place["kind"] in ("Beach", "Attraction", "Historic ship", "Fort", "Historic castle"):
        return 1
    return 2


def _item(place, day):
    item = {"name": place["name"], "kind": place["kind"], "lat": place["lat"],
            "lon": place["lon"]}
    if place["fee"] == "yes":
        item["fee"] = "entry fee"
    elif place["fee"] == "no":
        item["fee"] = "free entry"
    words = hours_words(place["hours"], day)
    if words:
        item["hours"] = words
    return item


class Places:
    """The saved places, with a lookup by distance."""

    def __init__(self, path=None):
        path = path or pois_path()
        with open(path, encoding="utf-8", newline="") as f:
            self.rows = [dict(r, lat=float(r["lat"]), lon=float(r["lon"]))
                         for r in csv.DictReader(f, delimiter="\t")]
        self._grid = _Grid(self.rows, lambda r: (r["lat"], r["lon"]))

    def __len__(self):
        return len(self.rows)

    def near(self, lat, lon, metres=NEAR_METRES):
        """[(place, metres)] within `metres`, nearest first."""
        cells = 2 if metres <= 1800 else math.ceil(metres / 1000) + 1
        found = [(r, metres_between(lat, lon, r["lat"], r["lon"]))
                 for r in self._grid.near(lat, lon, cells)]
        return sorted([f for f in found if f[1] <= metres], key=lambda f: f[1])

    def worth_seeing(self, lat, lon, metres):
        """How many sights within `metres` make a day out: beaches, attractions,
        museums, galleries, markets, gardens and nature reserves (not plain parks,
        which every suburb has)."""
        return sum(1 for p, _ in self.near(lat, lon, metres) if p["kind"] not in EVERYWHERE)

    def highlights(self, lat, lon, metres, most=3):
        """The best few places within `metres` (sights, then things to do, shopping and
        gardens; not the plain parks, playgrounds or cafés every suburb has), and how
        many such places there are: ([names], count)."""
        order = [g for g, _ in GROUPS]
        found = [(p, m) for p, m in self.near(lat, lon, metres) if p["kind"] not in EVERYWHERE]
        found.sort(key=lambda f: (order.index(f[0]["group"]),
                                  TODO_FIRST.index(f[0]["kind"]) if f[0]["kind"] in TODO_FIRST else 0,
                                  f[1]))
        names = []
        for p, _ in found:
            if p["name"] not in names:
                names.append(p["name"])
        return names[:most], len(names)

    def day_out(self, lat, lon, day, stations=(), stay="half"):
        """The places to list for a day out arriving at (lat, lon) on `day`, grouped:
        [(title, [{name, kind, fee, hours, walk, from?}])]. stations: other stops
        [(name, lat, lon)]; a place much nearer one of those says so."""
        plan = STAYS.get(stay, STAYS["half"])
        picked = {}
        found = {id(p): (p, m) for p, m in self.near(lat, lon, plan["metres"])}
        # Also what's a short walk from a station nearby (Williamstown Beach, for
        # Williamstown), at its distance from where you arrive.
        for _, s_lat, s_lon in stations:
            for p, m in self.near(s_lat, s_lon, plan["other"]):
                found.setdefault(id(p), (p, metres_between(lat, lon, p["lat"], p["lon"])))
        # Small "... Reserve"s (half of all the parks) only when there's no other park.
        # Nearest first, except Things to do: a cinema before a playground.
        ranked = sorted(found.values(), key=lambda f: (
            TODO_FIRST.index(f[0]["kind"]) if f[0]["kind"] in TODO_FIRST else 0, f[1]))
        if any(f[0]["group"] == "park" and not _reserve(f[0]) for f in ranked):
            ranked = [f for f in ranked if not _reserve(f[0])]
        else:
            first = next((f for f in ranked if _reserve(f[0])), None)
            ranked = [f for f in ranked if not _reserve(f[0]) or f is first]
        for place, metres in ranked:
            group = picked.setdefault(place["group"], [])
            most = (plan["parks"] if place["group"] == "park" else
                    plan["food"] if place["group"] == "food" else PER_GROUP)
            if len(group) >= most or any(p["name"] == place["name"] for p in group):
                continue
            item = _item(place, day)
            item["walk"] = walk_minutes(metres)
            nearer = min(((metres_between(place["lat"], place["lon"], s_lat, s_lon), name)
                          for name, s_lat, s_lon in stations), default=None)
            if nearer and walk_minutes(nearer[0]) + 5 <= item["walk"]:
                # Nearer another station: the walk from there.
                item["closer_to"] = nearer[1]
                item["closer_walk"] = walk_minutes(nearer[0])
            group.append(item)
        out, total = [], 0
        for key, title in GROUPS:
            items = picked.get(key, [])[:max(0, plan["most"] - total)]
            if items:
                out.append((title, items))
                total += len(items)
        return out

    def further(self, lat, lon, day, listed=(), stay="half"):
        """Sights beyond a short walk, up to FAR_METRES from (lat, lon), nearest first:
        [{name, kind, km, ...}] (not parks; none already in `listed`, a set of names).
        A longer walk or a local bus, which Compass doesn't plan, so only the
        straight-line distance is given."""
        out = []
        # The big days out first (Sovereign Hill, a zoo, a botanic garden), then the
        # rest, nearest first within each.
        ranked = sorted(self.near(lat, lon, FAR_METRES),
                        key=lambda f: (_far_rank(f[0]), f[1]))
        plan = STAYS.get(stay, STAYS["half"])
        if not plan["further"]:
            return []
        for place, metres in ranked:
            if metres <= plan["metres"] or place["kind"] in EVERYWHERE \
                    or place["group"] == "park" and place["kind"] != "Garden":
                continue
            if place["name"] in listed or any(p["name"] == place["name"] for p in out):
                continue
            item = _item(place, day)
            item["km"] = round(metres / 1000, 1)
            out.append(item)
            if len(out) == FAR_MOST:
                break
        return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    from .config import timetable_path
    from .timetable import Timetable
    if argv[:1] == ["download"]:
        tt = Timetable(timetable_path())
        stops = [(s.lat, s.lon) for s in tt.stations if s.lat]
        print(f"Downloading places near {len(stops):,} stations and stops from "
              "OpenStreetMap (Overpass API)...")
        try:
            rows = download(stops)
        except Exception as e:          # the saved copy stays as it was
            print(f"Couldn't download places ({type(e).__name__}: {e}). The saved copy "
                  "is unchanged; try again later: python -m compass.pois download")
            return 1
        path = save(rows)
        print(f"Saved {len(rows):,} places to {path}\nSource: {SOURCE}\n"
              "Commit it with the code: git add compass/pois.tsv")
        return 0
    if not argv:
        print(__doc__)
        return 2
    if not pois_path().exists():
        print("No places yet: run python -m compass.pois download")
        return 1
    tt = Timetable(timetable_path())
    found = tt.find_station(" ".join(argv))
    if not found:
        print(f"'{' '.join(argv)}' isn't a station or stop Compass knows.")
        return 1
    st = found[0][0]
    for title, items in Places().day_out(st.lat, st.lon, date.today()):
        print(title)
        for p in items:
            print(f"  {p['name']} ({p['kind']}), {p['walk']} min walk"
                  + (f", {p['hours']}" if p.get("hours") else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
