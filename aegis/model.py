"""Domain types. All times are whole seconds from the start of the day."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from math import ceil, sqrt

# Safety margins. They are hard constraints everywhere: no cost can buy a smaller one.
HEADWAY = 120  # between trains in the same direction, at both ends of a segment
CLEARANCE = 30  # after a train leaves a segment, before one may enter from the other end
JUNCTION_GAP = 60  # between any two trains crossing a junction
PLATFORM_GAP = 60  # between two trains using one platform
TURNAROUND = 120  # time at a platform before the first departure and after the last arrival
JUNCTION_SPEED = 16.0  # m/s; junctions are passed at this speed


@dataclass(frozen=True)
class Node:
    id: str
    x: float  # map position; for real-world scenarios a projection of lat/lon
    y: float
    platforms: int = 0  # 0 means junction: trains pass through but can't stop
    name: str = ""
    lat: float | None = None
    lon: float | None = None
    major: bool = False  # a hub: long-distance trains stop here

    @property
    def is_station(self) -> bool:
        return self.platforms > 0


@dataclass(frozen=True)
class Segment:
    """One track. `one_way` tracks run a -> b; the others are single track, used in both directions."""

    id: str
    a: str
    b: str
    length: float  # metres
    limit: float  # m/s
    one_way: bool = False


@dataclass(frozen=True)
class Train:
    id: str
    priority: int  # weight of its delay: 1 freight, 2 regional, 4 express
    vmax: float
    accel: float
    stops: tuple[str, ...]  # stations it must serve, in order, including both ends
    dwell: int
    depart: int  # earliest departure from the first stop
    kind: str = ""  # service category, for display and statistics only; planning uses priority
    name: str = ""


@dataclass(frozen=True)
class Visit:
    node: str
    arr: int
    dep: int  # equal to `arr` at junctions


@dataclass(frozen=True)
class Path:
    """What one train does: `segs[i]` connects `visits[i]` to `visits[i + 1]`."""

    visits: tuple[Visit, ...]
    segs: tuple[str, ...]

    @property
    def end(self) -> int:
        return self.visits[-1].arr

    def shifted(self, i: int, **kw) -> "Path":
        v = list(self.visits)
        v[i] = replace(v[i], **kw)
        return Path(tuple(v), self.segs)


Plan = dict[str, Path]


@dataclass
class Network:
    nodes: dict[str, Node]
    segments: dict[str, Segment]
    out: dict[str, list[tuple[str, str]]] = field(default_factory=dict)  # node -> [(segment, next node)]

    def __post_init__(self):
        self.out = {n: [] for n in self.nodes}
        for s in self.segments.values():
            if s.a not in self.nodes or s.b not in self.nodes:
                raise ValueError(f"segment {s.id} refers to an unknown node")
            self.out[s.a].append((s.id, s.b))
            if not s.one_way:
                self.out[s.b].append((s.id, s.a))

    def forward(self, seg: str, start: str) -> bool:
        return self.segments[seg].a == start


@dataclass
class World:
    """The network as it is right now: speed limits, closures and blocked platforms."""

    net: Network
    limits: dict[str, float] = field(default_factory=dict)
    closures: dict[str, list[tuple[int, int]]] = field(default_factory=dict)  # segment -> [start, end)
    blocked: dict[str, list[tuple[int, int, int]]] = field(default_factory=dict)  # station -> [start, end), platforms

    def profile(self, train: Train, seg: str, start: str, end: str) -> "Profile":
        s = self.net.segments[seg]
        v0, v1 = (0.0 if self.net.nodes[n].is_station else min(JUNCTION_SPEED, train.vmax) for n in (start, end))
        return Profile(s.length, v0, v1, min(train.vmax, self.limits.get(seg, s.limit)), train.accel)

    def run_time(self, train: Train, seg: str, start: str, end: str) -> int:
        return ceil(self.profile(train, seg, start, end).duration)


class Profile:
    """Fastest run over `length`: accelerate from v0, cruise, brake to v1. Trains stop at every station."""

    def __init__(self, length: float, v0: float, v1: float, vmax: float, a: float):
        vmax = max(vmax, 1.0)
        v0, v1 = min(v0, vmax), min(v1, vmax)
        peak = min(vmax, sqrt(a * length + (v0 * v0 + v1 * v1) / 2))
        peak = max(peak, v0, v1)  # segments are generated long enough for this never to matter
        self.v0, self.peak, self.v1, self.a, self.length = v0, peak, v1, a, length
        self.t1 = (peak - v0) / a
        self.t3 = (peak - v1) / a
        self.d1 = (peak + v0) / 2 * self.t1
        self.d3 = (peak + v1) / 2 * self.t3
        self.t2 = max(0.0, length - self.d1 - self.d3) / peak
        self.duration = self.t1 + self.t2 + self.t3

    def position(self, t: float) -> float:
        t = min(max(t, 0.0), self.duration)
        if t < self.t1:
            return self.v0 * t + self.a * t * t / 2
        if t < self.t1 + self.t2:
            return self.d1 + self.peak * (t - self.t1)
        left = self.duration - t
        return self.length - self.v1 * left - self.a * left * left / 2
