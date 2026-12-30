"""Dispatching without a plan: each train takes the next free resource on its shortest route.

This is why the planner exists. On single track, trains can end up waiting for each other in a circle.
The wait-for graph finds that circle: an edge t -> u means "t can't move until u does".
"""
from __future__ import annotations

from collections import defaultdict

from .model import PLATFORM_GAP, TURNAROUND, Train, World
from .planner import Planner, Start
from .reservations import Reservations


def cycle(waits: dict[str, set[str]]) -> list[str] | None:
    """A circle in a graph where t moves as soon as *any* blocker in its set leaves, or None.

    Trains whose blockers include someone who can still move are not deadlocked, so remove them
    repeatedly. Whatever is left waits only for each other.
    """
    stuck = {t: set(b) for t, b in waits.items() if b}
    while True:
        free = [t for t, b in stuck.items() if any(x not in stuck for x in b)]
        if not free:
            break
        for t in free:
            del stuck[t]
    if not stuck:
        return None
    path, t = [], min(stuck)
    while t not in path:
        path.append(t)
        t = min(stuck[t])
    return path[path.index(t) :]


def dispatch(world: World, trains: dict[str, Train], horizon: int = 12 * 3600, tick: int = 10) -> dict:
    """Returns how many trains arrived, and the first deadlock if there was one."""
    net, planner, empty = world.net, Planner(world), Reservations(world)
    routes = {t: planner.search(x, Start(None, x.depart), empty) for t, x in trains.items()}
    at_station: dict[str, set[str]] = defaultdict(set)
    using: dict[str, dict[str, bool]] = defaultdict(dict)  # segment -> train -> direction
    todo = {t: _legs(net, p) for t, p in routes.items() if p}
    state = {t: ["waiting", x.depart, 0] for t, x in trains.items() if t in todo}
    arrived, deadlock = 0, None
    for now in range(0, horizon, tick):
        waits: dict[str, set[str]] = {}
        for t in sorted(state, key=lambda t: (state[t][1], t)):
            phase, when, k = state[t]
            if now < when:
                continue
            leg = todo[t][k] if k < len(todo[t]) else None
            if phase == "waiting":  # outside the network, wants its first platform
                n = routes[t].visits[0].node
                if len(at_station[n]) < net.nodes[n].platforms:
                    at_station[n].add(t)
                    state[t] = ["ready", now + TURNAROUND, 0]
            elif phase == "ready":
                # Following another train is allowed; meeting one head-on, or on a leg through a junction, is not.
                alone = len(leg["segs"]) > 1
                blockers = {u for seg, fwd, _ in leg["segs"] for u, f in using[seg].items() if alone or f != fwd}
                if blockers:
                    waits[t] = blockers
                    continue
                for seg, fwd, _ in leg["segs"]:
                    using[seg][t] = fwd
                at_station[leg["from"]].discard(t)
                state[t] = ["moving", now + leg["run"], k]
            elif phase == "moving":  # at the end of the leg, wants a platform
                n = leg["to"]
                if len(at_station[n]) >= net.nodes[n].platforms:
                    waits[t] = set(at_station[n])
                    continue
                at_station[n].add(t)
                for seg, _, _ in leg["segs"]:
                    using[seg].pop(t)
                state[t] = ["ready", now + trains[t].dwell, k + 1] if k + 1 < len(todo[t]) else ["leaving", now + TURNAROUND + PLATFORM_GAP, k]
            elif phase == "leaving":
                at_station[leg["to"]].discard(t)
                del state[t]
                arrived += 1
        found = cycle(waits)
        if found:
            deadlock = {"time": now, "trains": found}
            break
        if not state:
            break
    return {"arrived": arrived, "total": len(todo), "deadlock": deadlock}


def _legs(net, path):
    out, cur = [], None
    for i, (sid, a, b) in enumerate(zip(path.segs, path.visits, path.visits[1:])):
        if cur is None:
            cur = {"from": a.node, "segs": [], "run": 0, "dep": a.dep}
        cur["segs"].append((sid, net.forward(sid, a.node), 0))
        if net.nodes[b.node].is_station:
            cur.update(to=b.node, run=b.arr - cur.pop("dep"))
            out.append(cur)
            cur = None
    return out
