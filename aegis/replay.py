"""Drives every train along the plan, tick by tick, and measures real distances.

The checker reasons about entry and exit times. This looks at positions in metres instead, from the physical
speed profile, so it also covers what happens in the middle of a segment.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .model import Path, Plan, Train, World


def locate(world: World, train: Train, path: Path, t: float) -> tuple[str, float] | None:
    """(segment, metres from its `a` end), (station, 0) or None if the train is not in the network."""
    if t < path.visits[0].arr or t >= path.visits[-1].dep:
        return None
    for i, v in enumerate(path.visits):
        if t < v.dep or i == len(path.segs):
            return v.node, 0.0
        n = path.visits[i + 1]
        if t < n.arr:
            sid = path.segs[i]
            prof = world.profile(train, sid, v.node, n.node)
            # A train held on the line takes longer than its fastest run. Where exactly it stops is not
            # modelled; it is drawn as covering the segment at a lower speed.
            d = prof.position((t - v.dep) * prof.duration / (n.arr - v.dep))
            seg = world.net.segments[sid]
            return sid, d if seg.a == v.node else seg.length - d
    raise AssertionError("unreachable")


@dataclass
class Report:
    ticks: int = 0
    trains_seen: int = 0
    #: Smallest gap between two trains that are both running freely.
    closest_metres: float = float("inf")
    problems: tuple[str, ...] = ()


def replay(world: World, trains: dict[str, Train], plan: Plan, tick: int = 5, start: int = 0) -> Report:
    r, problems = Report(trains_seen=len(plan)), []
    end = max(p.visits[-1].dep for p in plan.values())
    active = sorted(plan, key=lambda t: plan[t].visits[0].arr)
    for t in range(start, end + tick, tick):
        r.ticks += 1
        at = defaultdict(list)
        for tid in active:
            p = plan[tid]
            if p.visits[0].arr > t:
                break
            if t < p.visits[-1].dep and (spot := locate(world, trains[tid], p, t)):
                at[spot[0]].append((spot[1], tid, p))
        for where, here in at.items():
            if where in world.net.nodes:
                if len(here) > max(1, world.net.nodes[where].platforms):
                    problems.append(f"{t}: {len(here)} trains at {where}")
                continue
            here.sort(key=lambda x: x[0])
            ways = {_heading(world, p, where, t) for _, _, p in here}
            if len(ways) > 1:
                problems.append(f"{t}: trains facing each other on {where}: {[x[1] for x in here]}")
            # Trains leave a segment in the order they entered it, so they must also be in that order on it.
            entered = [_entry(p, where, t) for _, _, p in here]
            if entered != sorted(entered, reverse=ways == {True}):
                problems.append(f"{t}: overtaking on {where}: {[x[1] for x in here]}")
            for (d0, a, p), (d1, b, q) in zip(here, here[1:]):
                if not _held(world, trains[a], p, where, t) and not _held(world, trains[b], q, where, t):
                    r.closest_metres = min(r.closest_metres, d1 - d0)
    r.problems = tuple(problems)
    return r


def _on(path: Path, seg: str, t: int):
    return next((a, b) for s, a, b in zip(path.segs, path.visits, path.visits[1:]) if s == seg and a.dep <= t < b.arr)


def _heading(world: World, path: Path, seg: str, t: int) -> bool:
    return world.net.forward(seg, _on(path, seg, t)[0].node)


def _entry(path: Path, seg: str, t: int) -> int:
    return _on(path, seg, t)[0].dep


def _held(world: World, train: Train, path: Path, seg: str, t: int) -> bool:
    a, b = _on(path, seg, t)
    return b.arr - a.dep > world.run_time(train, seg, a.node, b.node)
