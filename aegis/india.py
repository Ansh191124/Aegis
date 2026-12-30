"""A stylised model of India's main trunk corridors, with synthetic train services.

What is real: station codes and names, approximate coordinates, approximate rail distances between
neighbouring stations on the Delhi-Mumbai, Delhi-Howrah, Delhi-Chennai, Mumbai-Chennai and Mumbai-Howrah
routes, and the broad mix of service categories.

What is not: the timetable. Services here are generated, not copied from any real schedule. Track layout is
simplified (most sections are modelled as double track, two sections as single track), signalling is a
fixed headway, and the Mumbai terminals are spread apart so they stay readable on a map.
Research data only: do not use it to operate anything.
"""
from __future__ import annotations

import heapq
import random
from math import ceil, cos, radians

from .model import Network, Node, Segment, Train

# code: (name, lat, lon, platforms, hub)
STATIONS: dict[str, tuple[str, float, float, int, bool]] = {
    "NDLS": ("New Delhi", 28.643, 77.220, 8, True),
    "MTJ": ("Mathura Jn", 27.480, 77.684, 4, False),
    "AGC": ("Agra Cantt", 27.159, 77.990, 4, True),
    "GWL": ("Gwalior", 26.221, 78.182, 3, False),
    "JHS": ("Jhansi Jn", 25.443, 78.583, 4, True),
    "BPL": ("Bhopal Jn", 23.267, 77.413, 5, True),
    "ET": ("Itarsi Jn", 22.613, 77.759, 3, False),
    "NGP": ("Nagpur", 21.153, 79.088, 6, True),
    "BPQ": ("Balharshah", 19.848, 79.351, 3, False),
    "WL": ("Warangal", 17.978, 79.606, 3, False),
    "BZA": ("Vijayawada Jn", 16.518, 80.620, 6, True),
    "GDR": ("Gudur Jn", 14.150, 79.850, 3, False),
    "MAS": ("Chennai Central", 13.083, 80.275, 7, True),
    "KOTA": ("Kota Jn", 25.180, 75.850, 4, True),
    "RTM": ("Ratlam Jn", 23.330, 75.030, 3, False),
    "BRC": ("Vadodara Jn", 22.310, 73.180, 5, True),
    "ST": ("Surat", 21.205, 72.840, 4, True),
    "BCT": ("Mumbai Central", 18.969, 72.819, 6, True),
    "CSMT": ("Mumbai CSMT", 18.760, 73.080, 7, True),  # moved ~25 km so it does not sit on top of BCT
    "KYN": ("Kalyan Jn", 19.235, 73.130, 5, False),
    "PUNE": ("Pune Jn", 18.529, 73.874, 6, True),
    "SUR": ("Solapur", 17.660, 75.910, 4, False),
    "RC": ("Raichur", 16.205, 77.355, 3, False),
    "GTL": ("Guntakal Jn", 15.171, 77.364, 3, False),
    "RU": ("Renigunta Jn", 13.632, 79.515, 3, False),
    "CNB": ("Kanpur Central", 26.454, 80.350, 6, True),
    "PRYJ": ("Prayagraj Jn", 25.443, 81.825, 5, True),
    "DDU": ("Pt DD Upadhyaya Jn", 25.282, 83.119, 5, True),
    "GAYA": ("Gaya Jn", 24.799, 84.999, 4, False),
    "DHN": ("Dhanbad Jn", 23.795, 86.431, 4, False),
    "ASN": ("Asansol Jn", 23.685, 86.974, 4, True),
    "HWH": ("Howrah Jn", 22.583, 88.342, 8, True),
    "KGP": ("Kharagpur Jn", 22.330, 87.320, 5, True),
    "TATA": ("Tatanagar Jn", 22.777, 86.202, 3, False),
    "R": ("Raipur Jn", 21.257, 81.629, 5, True),
    "BSL": ("Bhusaval Jn", 21.044, 75.785, 4, True),
}
JUNCTIONS = {"DR": ("Dadar (junction)", 19.050, 72.960)}  # trains pass but do not stop

KMH = 1 / 3.6
# (a, b, rail km, speed limit km/h, double track)
EDGES = [
    ("NDLS", "MTJ", 141, 130, True), ("MTJ", "KOTA", 324, 130, True), ("KOTA", "RTM", 266, 130, True),
    ("RTM", "BRC", 261, 130, True), ("BRC", "ST", 129, 130, True), ("ST", "BCT", 263, 130, True),
    ("BCT", "DR", 9, 60, True), ("CSMT", "DR", 11, 60, True), ("DR", "KYN", 45, 100, True),
    ("KYN", "PUNE", 140, 110, True), ("PUNE", "SUR", 248, 110, True), ("SUR", "RC", 210, 110, True),
    ("RC", "GTL", 160, 110, True), ("GTL", "RU", 300, 110, True), ("RU", "MAS", 135, 110, True),
    ("NDLS", "CNB", 440, 130, True), ("CNB", "PRYJ", 194, 130, True), ("PRYJ", "DDU", 138, 130, True),
    ("DDU", "GAYA", 195, 130, True), ("GAYA", "DHN", 190, 130, True), ("DHN", "ASN", 70, 110, True),
    ("ASN", "HWH", 215, 130, True),
    ("MTJ", "AGC", 58, 130, True), ("AGC", "GWL", 118, 130, True), ("GWL", "JHS", 101, 130, True),
    ("JHS", "BPL", 291, 130, True), ("BPL", "ET", 96, 130, True), ("ET", "NGP", 295, 130, True),
    ("NGP", "BPQ", 220, 110, True), ("BPQ", "WL", 245, 110, True), ("WL", "BZA", 220, 130, True),
    ("BZA", "GDR", 210, 130, True), ("GDR", "MAS", 138, 130, True),
    ("KYN", "BSL", 400, 110, True), ("BSL", "NGP", 390, 110, True), ("BSL", "ET", 290, 110, True),
    ("NGP", "R", 290, 110, True), ("R", "TATA", 570, 110, True), ("TATA", "KGP", 130, 110, True),
    ("KGP", "HWH", 115, 130, True),
    # Capacity-constrained links that give the planner real alternatives when a trunk closes.
    ("KOTA", "BPL", 400, 100, False), ("CNB", "JHS", 230, 100, False),
]

# kind: (label, priority, cruising speed km/h, accel m/s2, dwell s, share, nominal passengers)
# Cruising speeds are set below the line limits so average speeds land near, though still above, real
# ones: the generated timetable is an idealised one, with no crew, rake or maintenance constraints.
KINDS = {
    "VB": ("Vande Bharat", 5, 110, 0.7, 120, 0.09, 1100),
    "RJ": ("Rajdhani", 5, 100, 0.5, 240, 0.08, 1200),
    "SF": ("Superfast", 3, 90, 0.45, 180, 0.16, 1400),
    "EX": ("Mail/Express", 2, 75, 0.4, 150, 0.26, 1500),
    "PS": ("Passenger", 1, 60, 0.5, 60, 0.14, 1000),
    "FR": ("Freight", 1, 55, 0.1, 120, 0.27, 0),
}
PASSENGERS = {k: v[6] for k, v in KINDS.items()}
LABELS = {k: v[0] for k, v in KINDS.items()}

# Where the twin clock starts: far enough in that trains are already running everywhere.
START = 36 * 3600


def _xy(lat: float, lon: float) -> tuple[float, float]:
    """Equirectangular projection onto a 600 x 600 map, scaled so a degree of latitude is 33.5 units."""
    k = 33.5
    return round((lon - 71.0) * k * cos(radians(22)), 1), round((29.5 - lat) * k, 1)


def network() -> Network:
    nodes, segs = {}, {}
    for code, (name, lat, lon, plat, hub) in STATIONS.items():
        x, y = _xy(lat, lon)
        nodes[code] = Node(code, x, y, plat, name, lat, lon, hub)
    for code, (name, lat, lon) in JUNCTIONS.items():
        x, y = _xy(lat, lon)
        nodes[code] = Node(code, x, y, 0, name, lat, lon)
    for a, b, km, kmh, double in EDGES:
        limit = kmh * KMH
        if double:
            segs[f"{a}-{b}"] = Segment(f"{a}-{b}", a, b, km * 1000.0, limit, True)
            segs[f"{b}-{a}"] = Segment(f"{b}-{a}", b, a, km * 1000.0, limit, True)
        else:
            segs[f"{a}-{b}"] = Segment(f"{a}-{b}", a, b, km * 1000.0, limit, False)
    return Network(nodes, segs)


def _routes(net: Network):
    """Shortest route (by distance) between every pair of stations, ignoring track direction."""
    adj: dict[str, list[tuple[str, float]]] = {n: [] for n in net.nodes}
    for s in net.segments.values():
        adj[s.a].append((s.b, s.length))
        adj[s.b].append((s.a, s.length))
    out = {}
    for src in net.nodes:
        dist, prev, heap = {}, {}, [(0.0, src, None)]
        while heap:
            d, n, p = heapq.heappop(heap)
            if n in dist:
                continue
            dist[n], prev[n] = d, p
            for m, w in adj[n]:
                heapq.heappush(heap, (d + w, m, n))
        for dst in net.nodes:
            if dst != src and dst in dist:
                path, n = [], dst
                while n is not None:
                    path.append(n)
                    n = prev[n]
                out[src, dst] = (dist[dst] / 1000, path[::-1])
    return out


# Relative demand by hour of day, for passenger services (peaks early morning and evening) and freight.
_PASSENGER_HOURS = [2, 1, 1, 1, 2, 4, 5, 5, 4, 3, 3, 3, 3, 3, 3, 4, 5, 6, 6, 6, 5, 4, 3, 2]
_FREIGHT_HOURS = [3] * 24


def trains(net: Network, count: int, seed: int = 1, days: float = 2.5) -> list[Train]:
    """`count` services spread over `days` days. Departures follow a daily rhythm, per category."""
    rng = random.Random(seed * 104729 + count)
    routes = _routes(net)
    stations = [n for n, v in net.nodes.items() if v.is_station]
    hubs = [n for n in stations if net.nodes[n].major]
    horizon = int(days * 86400)
    out: list[Train] = []
    serial: dict[str, int] = {}
    kinds, shares = list(KINDS), [KINDS[k][5] for k in KINDS]
    guard = 0
    while len(out) < count and guard < count * 200:
        guard += 1
        kind = rng.choices(kinds, shares)[0]
        label, prio, kmh, accel, dwell, _, _ = KINDS[kind]
        pool = hubs if kind in ("VB", "RJ", "SF") else stations
        a, b = rng.sample(pool, 2)
        if kind == "PS":  # a short local run: pick the end among stations two to five hops away
            near = [n for n in stations if n != a and 2 <= len(routes[a, n][1]) - 1 <= 5]
            b = rng.choice(near)
        km, path = routes[a, b]
        if kind == "RJ" and km < 900 or kind == "VB" and not 250 <= km <= 1300 or kind == "SF" and km < 400:
            continue
        mid = [n for n in path[1:-1] if net.nodes[n].is_station]
        if kind in ("VB", "RJ"):
            keep = [n for n in mid if net.nodes[n].major]
        elif kind == "SF":
            keep = [n for n in mid if net.nodes[n].major or rng.random() < 0.25]
        elif kind == "EX":
            keep = [n for n in mid if net.nodes[n].major or rng.random() < 0.5]
        elif kind == "PS":
            keep = mid
        else:  # freight runs between terminals
            keep = []
        weights = _FREIGHT_HOURS if kind == "FR" else _PASSENGER_HOURS
        depart = horizon
        while depart >= horizon:  # a day, an hour in it (by the daily rhythm), and a minute in that
            depart = rng.randrange(ceil(days)) * 86400 + rng.choices(range(24), weights)[0] * 3600 + rng.randrange(3600)
        serial[kind] = serial.get(kind, 0) + 1
        stops = (a, *keep, b)
        name = f"{net.nodes[a].name} to {net.nodes[b].name}"
        out.append(Train(f"{kind}{serial[kind]:03}", prio, kmh * KMH, accel, stops, dwell, 600 + depart, kind, name))
    return sorted(out, key=lambda t: (t.depart, t.id))
