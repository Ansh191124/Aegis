"""Reproducible synthetic networks and train services. The same seed always gives the same scenario."""
from __future__ import annotations

import json
import random
from dataclasses import asdict

from .model import Network, Node, Segment, Train

KINDS = {  # name: (priority, top speed m/s, acceleration m/s2, dwell s, share)
    "express": (4, 44.0, 0.5, 60, 0.25),
    "regional": (2, 33.0, 0.6, 45, 0.5),
    "freight": (1, 22.0, 0.25, 30, 0.25),
}


def network(columns: int = 7, seed: int = 1) -> Network:
    """Two main lines, joined by single-track links through junctions.

    The northern line is double track (two one-way tracks). The southern line is single track, so trains
    must meet at stations. The links give the planner real alternatives when something closes.
    """
    rng = random.Random(seed)
    nodes, segs = {}, {}

    def seg(a, b, km, limit, one_way=False):
        sid = f"{a}-{b}"
        segs[sid] = Segment(sid, a, b, km * 1000, limit, one_way)

    for c in range(columns):
        nodes[f"N{c}"] = Node(f"N{c}", c * 160 + 60, 90 + rng.randint(-15, 15), rng.choice([3, 4]))
        nodes[f"S{c}"] = Node(f"S{c}", c * 160 + 60, 330 + rng.randint(-15, 15), rng.choice([2, 3]))
        if c:
            km = rng.uniform(6, 12)
            seg(f"N{c-1}", f"N{c}", km, 44.0, True)
            seg(f"N{c}", f"N{c-1}", km, 44.0, True)
            seg(f"S{c-1}", f"S{c}", rng.uniform(5, 11), 33.0)
    for c in range(0, columns, 2):
        # A junction halfway, so trains on different links share a resource they can't wait on.
        j = f"J{c}"
        nodes[j] = Node(j, c * 160 + 60, 210)
        seg(f"N{c}", j, rng.uniform(3, 5), 28.0)
        seg(j, f"S{c}", rng.uniform(3, 5), 28.0)
        if c + 1 < columns:
            seg(j, f"S{c+1}", rng.uniform(4, 7), 28.0)
    return Network(nodes, segs)


def trains(net: Network, count: int, seed: int = 1, hours: float = 4.0) -> list[Train]:
    rng = random.Random(seed * 7919 + count)
    lines = {l: sorted((n for n in net.nodes if n[0] == l), key=lambda n: int(n[1:])) for l in "NS"}
    out = []
    for i in range(count):
        kind = rng.choices(list(KINDS), [k[4] for k in KINDS.values()])[0]
        prio, vmax, accel, dwell, _ = KINDS[kind]
        a, b = rng.sample(range(len(lines["N"])), 2)
        start_line = rng.choice("NNS")
        end_line = start_line if rng.random() < 0.7 else ("S" if start_line == "N" else "N")
        first, last = lines[start_line][a], lines[end_line][b]
        middle = lines[start_line][a + 1 : b] if a < b else lines[start_line][b + 1 : a][::-1]
        stops = [n for n in middle if kind == "regional" or (kind == "express" and rng.random() < 0.3)]
        out.append(Train(f"{kind[0].upper()}{i:03}", prio, vmax, accel, (first, *stops, last), dwell, 600 + rng.randrange(int(hours * 3600))))
    return sorted(out, key=lambda t: (t.depart, t.id))


def dump(net: Network, services: list[Train]) -> str:
    return json.dumps({"nodes": [asdict(n) for n in net.nodes.values()], "segments": [asdict(s) for s in net.segments.values()], "trains": [asdict(t) for t in services]}, indent=1)


def load(text: str) -> tuple[Network, list[Train]]:
    d = json.loads(text)
    net = Network({n["id"]: Node(**n) for n in d["nodes"]}, {s["id"]: Segment(**s) for s in d["segments"]})
    services = [Train(**{**t, "stops": tuple(t["stops"])}) for t in d["trains"]]
    for t in services:
        for s in t.stops:
            if s not in net.nodes or not net.nodes[s].is_station:
                raise ValueError(f"train {t.id} stops at {s}, which is not a station")
    return net, services
