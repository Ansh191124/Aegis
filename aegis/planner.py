"""Finds the fastest conflict-free path for one train at a time, around the trains already planned.

This is safe-interval path planning: a search state is (next stop, station, free platform interval), and
arriving earlier in the same state is never worse. Trains wait only at stations. Between two stations they
follow a leg, which may pass junctions but never stops at one.
"""
from __future__ import annotations

import heapq
import random
from collections import defaultdict
from dataclasses import dataclass
from itertools import count

from .model import PLATFORM_GAP, TURNAROUND, Network, Path, Plan, Train, Visit, World
from .reservations import Reservations


@dataclass(frozen=True)
class Start:
    """Where a train is fixed so far. `path` ends at the station it is at or committed to reach."""

    path: Path | None  # None: not in the network yet
    ready: int  # earliest departure from there


def legs(net: Network) -> dict[str, list[tuple[tuple[str, ...], tuple[str, ...]]]]:
    """station -> [(segments, nodes)] for every way to a next station that passes only junctions."""
    out = defaultdict(list)
    for s in (n for n, v in net.nodes.items() if v.is_station):
        stack = [((), (s,))]
        while stack:
            segs, nodes = stack.pop()
            for sid, nxt in net.out[nodes[-1]]:
                if nxt in nodes:
                    continue
                if net.nodes[nxt].is_station:
                    out[s].append((segs + (sid,), nodes + (nxt,)))
                else:
                    stack.append((segs + (sid,), nodes + (nxt,)))
    return out


class Planner:
    def __init__(self, world: World):
        self.world, self.net = world, world.net
        self.legs = legs(world.net)
        self._timed: dict = {}
        self._bounds: dict = {}
        self.expanded = 0

    def _leg(self, train: Train, segs, nodes):
        """Offsets of each segment from the departure. Trains of one kind share them."""
        key = (train.vmax, train.accel, segs, nodes[0])  # a single track runs both ways, so the start matters
        if key not in self._timed:
            rows, t = [], 0
            for sid, a, b in zip(segs, nodes, nodes[1:]):
                run = self.world.run_time(train, sid, a, b)
                rows.append((sid, self.net.forward(sid, a), t, t + run, None if self.net.nodes[b].is_station else b))
                t += run
            self._timed[key] = rows
        return self._timed[key]

    def bound(self, train: Train, target: str) -> dict[str, int]:
        """Dijkstra backwards on an empty network: a lower bound on the time to `target`, for A*."""
        key = (train.vmax, train.accel, target)
        if key not in self._bounds:
            back = defaultdict(list)
            for s, options in self.legs.items():
                for segs, nodes in options:
                    back[nodes[-1]].append((s, self._leg(train, segs, nodes)[-1][3]))
            dist, heap = {}, [(0, target)]
            while heap:
                d, n = heapq.heappop(heap)
                if n not in dist:
                    dist[n] = d
                    for m, w in back[n]:
                        heapq.heappush(heap, (d + w, m))
            self._bounds[key] = dist
        return self._bounds[key]

    def search(self, train: Train, start: Start, res: Reservations) -> Path | None:
        """Earliest arrival at the last stop, or None if the train can't get there."""
        stops = train.stops
        tails = [0] * len(stops)  # lower bound from stop i to the end
        for i in range(len(stops) - 2, -1, -1):
            hop = self.bound(train, stops[i + 1]).get(stops[i])
            if hop is None:
                return None
            tails[i] = tails[i + 1] + hop + (train.dwell if i + 1 < len(stops) - 1 else 0)

        def estimate(k, node):
            if k == len(stops):
                return 0
            d = self.bound(train, stops[k]).get(node)
            return None if d is None else d + (train.dwell if k < len(stops) - 1 and node != stops[k] else 0) + tails[k]

        free: dict[str, list] = {}

        def platforms(n):
            if n not in free:
                free[n] = res.free_platform(n)
            return free[n]

        heap, tie, best = [], count(), {}

        def push(k, node, slot, arr, ready, back):
            h = estimate(k, node)
            key = (k, node, slot)
            if h is not None and ready < best.get(key, 10**12):
                best[key] = ready
                heapq.heappush(heap, (ready + h, next(tie), ready, k, node, slot, arr, back))

        if start.path is None:
            node = stops[0]
            for slot, (a, b) in enumerate(platforms(node)):
                ready = max(start.ready, a + TURNAROUND)
                if ready + PLATFORM_GAP <= b:
                    push(1, node, slot, None, ready, None)
        else:
            here = start.path.visits[-1]
            it = iter([v.node for v in start.path.visits])
            k = 0
            while k < len(stops) and stops[k] in it:
                k += 1
            if k == len(stops):
                return start.path
            for slot, (a, b) in enumerate(platforms(here.node)):
                if a <= here.arr < b:
                    push(k, here.node, slot, here.arr, start.ready, None)

        while heap:
            _, _, ready, k, node, slot, arr, back = heapq.heappop(heap)
            if ready > best[(k, node, slot)]:
                continue
            self.expanded += 1
            if k == len(stops):
                return self._rebuild(start, (node, arr, back))
            leave_by = platforms(node)[slot][1] - PLATFORM_GAP
            for segs, nodes in self.legs[node]:
                leg = self._leg(train, segs, nodes)
                run, dest = leg[-1][3], nodes[-1]
                last = dest == stops[k] and k == len(stops) - 1
                stay = TURNAROUND if last else train.dwell if dest == stops[k] else 0
                for s2, (a, b) in enumerate(platforms(dest)):
                    if b < ready + run or a > leave_by + run:
                        continue
                    dep = res.earliest(leg, max(ready, a - run), min(leave_by, b - run - stay - PLATFORM_GAP))
                    if dep is None:
                        continue
                    at = dep + run
                    push(k + (dest == stops[k]), dest, s2, at, at if last else at + stay, (node, arr, dep, leg, nodes, back))
        return None

    def _rebuild(self, start: Start, end) -> Path:
        node, arr, back = end
        visits, segs = [Visit(node, arr, arr + TURNAROUND)], []
        while back:
            node, arr0, dep, leg, nodes, back = back
            for (sid, _, _, o2, junction) in reversed(leg):
                if junction:
                    visits.append(Visit(junction, dep + o2, dep + o2))
                segs.append(sid)
            visits.append(Visit(node, dep - TURNAROUND if arr0 is None else arr0, dep))
        # `segs` and `visits` were collected backwards, with each leg's last junction first.
        visits.reverse()
        segs.reverse()
        if start.path is None:
            return Path(tuple(visits), tuple(segs))
        return Path(start.path.visits[:-1] + tuple(visits), start.path.segs + tuple(segs))

    def plan_all(self, trains: dict[str, Train], starts: dict[str, Start], order: list[str], retries: int = 25) -> tuple[Plan, list[str]]:
        """Plans trains in `order`. A train that gets stuck moves to the front, and planning restarts.

        Returns the plan and the trains that could not be placed (they are not in the plan).
        """
        fixed = [t for t, s in starts.items() if s.path is not None]
        best: tuple[Plan, list[str]] | None = None
        for attempt in range(retries):
            res, plan, stuck = Reservations(self.world), {}, []
            for t in fixed:
                res.add(t, starts[t].path, hold_last=True)
            for t in order:
                if starts[t].path is not None:
                    res.remove(t)
                path = self.search(trains[t], starts[t], res)
                if path:
                    plan[t] = path
                    res.add(t, path)
                else:
                    stuck.append(t)
                    if starts[t].path is not None:
                        res.add(t, starts[t].path, hold_last=True)
            if best is None or len(stuck) < len(best[1]):
                best = plan, stuck
            on_track = [t for t in stuck if starts[t].path is not None]
            if not on_track:
                break
            order = on_track + [t for t in order if t not in on_track]
        return best

    def improve(self, trains: dict[str, Train], starts: dict[str, Start], plan: Plan, cost, rounds: int = 400, seed: int = 1) -> Plan:
        """Local search from a valid plan: take a few trains out, replan them around the rest, keep gains.

        `cost(train, path)` is what to minimise. The plan is valid after every step, so this can stop anywhere.
        The number of rounds, not the clock, ends the search, so the same input always gives the same plan.
        """
        rng, plan = random.Random(seed), dict(plan)
        res = Reservations(self.world)
        for t, p in plan.items():
            res.add(t, p)
        movable = [t for t, p in plan.items() if starts[t].path is None or len(starts[t].path.visits) < len(p.visits)]

        def attempt(group):
            before = sum(cost(t, plan[t]) for t in group)
            for t in group:
                res.remove(t)
            # Until it is replanned, a train that is already in the network keeps the platform it stands on.
            for t in group[1:]:
                if starts[t].path is not None:
                    res.add(t, starts[t].path, hold_last=True)
            new = {}
            for t in group:
                res.remove(t)
                path = self.search(trains[t], starts[t], res)
                if path is None:
                    break
                new[t] = path
                res.add(t, path)
            better = len(new) == len(group) and sum(cost(t, p) for t, p in new.items()) < before
            if better:
                plan.update(new)
            else:
                for t in group:
                    res.remove(t)
                    res.add(t, plan[t])
            return better

        gained = True
        while gained:
            gained = False
            for t in sorted(movable, key=lambda t: (plan[t].visits[0].dep, t)):
                if cost(t, plan[t]) > 0:
                    gained |= attempt([t])
        for _ in range(rounds):
            late = [t for t in movable if cost(t, plan[t]) > 0]
            if not late:
                break
            first = rng.choice(late)
            # Trains that move at about the same time are the ones that get in each other's way.
            near = sorted((t for t in movable if t != first), key=lambda t: (abs(plan[t].visits[0].dep - plan[first].visits[0].dep), t))[:14]
            group = [first, *rng.sample(near, min(len(near), rng.randint(1, 5)))]
            rng.shuffle(group)
            attempt(group)
        return plan
