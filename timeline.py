"""Prepare dated routes from a Google Maps Timeline semanticSegments export."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
import json
import math

from geonamescache import GeonamesCache

METROS = {
    "Helsinki metro": ((24.89, 60.22), 31),
    "Antwerp": ((4.42, 51.22), 15),
}
GROUND_MODES = {"IN_TRAIN", "IN_BUS", "IN_PASSENGER_VEHICLE", "IN_FERRY", "MOTORCYCLING"}
AIRPORTS = (
    ("Helsinki", (24.97, 60.32)), ("Rovaniemi", (25.83, 66.56)),
    ("Stockholm", (17.93, 59.65)), ("Bucharest", (26.08, 44.57)),
    ("Paris", (2.57, 49)), ("Beauvais", (2.11, 49.46)),
    ("Frankfurt", (8.57, 50.05)), ("Belgrade", (20.29, 44.82)),
    ("Venice", (12.34, 45.51)), ("Naples", (14.29, 40.88)),
    ("Warsaw", (20.97, 52.17)), ("Copenhagen", (12.64, 55.63)),
    ("Brussels", (4.48, 50.90)), ("Charleroi", (4.47, 50.47)),
    ("Shanghai", (121.81, 31.15)), ("Shanghai", (121.33, 31.2)),
    ("Shenzhen", (113.81, 22.63)), ("Taipei", (121.23, 25.08)),
    ("Xi’an", (108.78, 34.45)),
)


def distance(a, b):
    lon, lat = map(math.radians, (b[0]-a[0], b[1]-a[1]))
    value = math.sin(lat/2)**2 + math.cos(math.radians(a[1])) * math.cos(math.radians(b[1])) * math.sin(lon/2)**2
    return 12742 * math.asin(math.sqrt(min(1, value)))


def coordinate(value):
    if not isinstance(value, str):
        return None
    try:
        lat, lon = map(float, value.replace("°", "").split(","))
    except ValueError:
        return None
    return (lon, lat) if -180 <= lon <= 180 and -90 < lat < 90 else None


def date_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


@lru_cache(maxsize=1)
def city_bins():
    bins = defaultdict(list)
    for row in GeonamesCache(min_city_population=500).get_cities().values():
        pos = (row["longitude"], row["latitude"])
        penalty = max(0, 6-math.log10(max(1, row["population"])))
        bins[tuple(map(math.floor, pos))].append((row["name"], pos, penalty))
    return bins


def city(point, flight):
    if flight:
        name, pos = min(AIRPORTS, key=lambda airport: distance(airport[1], point))
        if distance(pos, point) < 8:
            return name
    ix, iy = map(math.floor, point)
    bins = city_bins()
    candidates = (
        (name, pos, penalty) for x in range(ix-1, ix+2) for y in range(iy-1, iy+2)
        for name, pos, penalty in bins.get((x, y), ())
        if abs(pos[0]-point[0]) < .6 and abs(pos[1]-point[1]) < .36
    )
    best = min(candidates, key=lambda entry: distance(point, entry[1])+entry[2], default=None)
    return best[0] if best else "Recorded location"


def metro(point):
    return next((name for name, (center, radius) in METROS.items()
                 if distance(point, center) < radius), None)


def great_circle(a, b):
    def xyz(point):
        lon, lat = map(math.radians, point)
        return math.cos(lon)*math.cos(lat), math.sin(lon)*math.cos(lat), math.sin(lat)

    p, q = xyz(a), xyz(b)
    angle = math.acos(max(-1, min(1, sum(x*y for x, y in zip(p, q)))))
    if angle < 1e-8 or abs(math.sin(angle)) < 1e-8:
        return [a, b]
    result = []
    for i in range(81):
        fraction = i/80
        x, y, z = (math.sin((1-fraction)*angle)/math.sin(angle)*u
                   + math.sin(fraction*angle)/math.sin(angle)*v for u, v in zip(p, q))
        result.append((math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))))
    return result


def extract_activity(segment, start, end, gps, times):
    activity = segment.get("activity")
    if not activity or end <= start:
        return None

    p = coordinate((activity.get("start") or {}).get("latLng"))
    q = coordinate((activity.get("end") or {}).get("latLng"))
    if p is None or q is None:
        return None

    mode = (activity.get("topCandidate") or {}).get("type") or "UNKNOWN"
    direct = distance(p, q)
    try:
        km = float(activity.get("distanceMeters") or 0) / 1000
    except (ValueError, TypeError):
        km = 0
    km = km if math.isfinite(km) and km > 0 else direct
    if direct < .05 and km < .2:
        return None

    flight = mode == "FLYING" and direct >= 80
    if mode == "FLYING" and not flight:
        if direct < 1:
            return None
        mode = "UNKNOWN"

    area = metro(p)
    same_metro = area is not None and metro(q) == area
    origin = destination = ""
    if flight or not same_metro:
        origin, destination = city(p, flight), city(q, flight)
    intercity = flight or (not same_metro and (direct >= 20 or
        (direct >= 8 and km >= 12 and origin != destination and mode in GROUND_MODES)))
    if not intercity and not same_metro:
        return None

    if flight:
        arc = great_circle(p, q)
        samples = [(start+(end-start)*i/(len(arc)-1), point) for i, point in enumerate(arc)]
    else:
        nearby = gps[bisect_right(times, start):bisect_left(times, end)]
        limit = max(3, km*1.45, direct*1.4)
        samples = [(start, p), *((t, point) for t, point in nearby
                                  if distance(p, point)+distance(q, point) < limit), (end, q)]
    runs = []
    for a, b in zip(samples, samples[1:]):
        separation = distance(a[1], b[1])
        close = separation < 1.8 or (b[0]-a[0] < 360 and separation < 13)
        if separation > .01 and b[0] > a[0]:
            runs.append((a, b, close and not flight))
    if not runs:
        return None
    return dict(t=start, u=end, mode=mode, km=km, points=runs, p=p, q=q,
                origin=origin, dest=destination, area=None if intercity else area)


def read_segments(path):
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict) or not isinstance(raw.get("semanticSegments"), list):
        raise ValueError("Expected a Google Maps Timeline JSON export with a semanticSegments list.")
    return raw["semanticSegments"]


def load_timeline(path):
    ranges, records, gps = {}, defaultdict(list), set()
    for row in read_segments(path):
        if not isinstance(row, dict):
            continue
        start, end = date_time(row.get("startTime")), date_time(row.get("endTime"))
        if start is not None and end is not None and end >= start:
            year = start.year
            t, u = start.timestamp(), end.timestamp()
            first, last = ranges.get(year, (t, u))
            ranges[year] = (min(t, first), max(u, last))
            if row.get("activity"):
                records[year].append((row, t, u))
        for sample in row.get("timelinePath") or ():
            if not isinstance(sample, dict):
                continue
            when, point = date_time(sample.get("time")), coordinate(sample.get("point"))
            if when is not None and point is not None:
                gps.add((when.timestamp(), point))

    gps = sorted(gps)
    times = [t for t, _ in gps]
    years = {}
    for year, values in records.items():
        local, legs = [], []
        for record, start, end in sorted(values, key=lambda item: item[1]):
            route = extract_activity(record, start, end, gps, times)
            if route is not None:
                (local if route["area"] else legs).append(route)
        if local or legs:
            years[year] = dict(start=ranges[year][0], end=ranges[year][1], local=local, legs=legs)
    return years


def shot_lists(data):
    """Interleave local groups and intercity legs without duplicating travel."""
    intercity = [{"kind": "leg", "events": [route]} for route in data["legs"]]
    detailed = []
    pending = iter(data["local"])
    next_local = next(pending, None)
    cursor = data["start"]

    def add_local(limit):
        nonlocal next_local
        groups = []
        while next_local is not None and next_local["t"] < limit:
            route = next_local
            next_local = next(pending, None)
            if route["t"] < cursor or route["u"] > limit:
                continue
            if (not groups or route["area"] != groups[-1][0]["area"]
                    or route["t"]-groups[-1][0]["t"] > 5*86400):
                groups.append([])
            groups[-1].append(route)
        detailed.extend({"kind": "city", "events": group} for group in groups)

    for shot in intercity:
        route = shot["events"][0]
        add_local(route["t"])
        detailed.append(shot)
        cursor = route["u"]
    add_local(float("inf"))
    return intercity, detailed
