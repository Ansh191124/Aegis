"""The safety gate. Every plan must pass it before it is committed.

It shares no code with the planners: it looks only at finished plans and compares every pair of trains
that use the same resource. A bug in a planner therefore shows up here instead of being repeated.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from .model import CLEARANCE, HEADWAY, JUNCTION_GAP, PLATFORM_GAP, Plan, Train, World


def violations(world: World, trains: dict[str, Train], plan: Plan, now: int | None = None) -> list[str]:
    """`now` marks the moment the current disruptions began; anything already under way then is exempt from them."""
    net, bad = world.net, []
    use, passes, stays = defaultdict(list), defaultdict(list), defaultdict(list)

    for tid, path in plan.items():
        t = trains[tid]
        if len(path.segs) != len(path.visits) - 1:
            bad.append(f"{tid}: malformed path")
            continue
        served = [v.node for v in path.visits]
        it = iter(served)
        if served[0] != t.stops[0] or served[-1] != t.stops[-1] or not all(s in it for s in t.stops):
            bad.append(f"{tid}: does not serve its stops in order")
        for i, v in enumerate(path.visits):
            station = net.nodes[v.node].is_station
            if v.dep < v.arr or (not station and v.dep != v.arr):
                bad.append(f"{tid}: impossible stay at {v.node}")
            if station:
                stays[v.node].append((v.arr, v.dep, tid))
            else:
                passes[v.node].append((v.arr, tid))
        if path.visits[0].dep < t.depart:
            bad.append(f"{tid}: departs before its timetable")
        for sid, a, b in zip(path.segs, path.visits, path.visits[1:]):
            s = net.segments[sid]
            if (s.a, s.b) != (a.node, b.node) and (s.one_way or (s.b, s.a) != (a.node, b.node)):
                bad.append(f"{tid}: {sid} does not lead from {a.node} to {b.node}")
                continue
            started_before = now is not None and a.dep < now
            if not started_before and b.arr - a.dep < world.run_time(t, sid, a.node, b.node):
                bad.append(f"{tid}: too fast on {sid}")
            for c0, c1 in world.closures.get(sid, []):
                if a.dep < c1 and b.arr > c0 and not a.dep < c0:
                    bad.append(f"{tid}: on {sid} while it is closed")
            use[sid].append((a.dep, b.arr, s.a == a.node, tid))

    for sid, rows in use.items():
        for p, q in combinations(sorted(rows), 2):
            if p[3] == q[3]:
                continue  # a train that reverses at a station can't conflict with itself
            if p[2] == q[2]:
                if q[0] - p[0] < HEADWAY or q[1] - p[1] < HEADWAY:
                    bad.append(f"{sid}: {q[3]} follows {p[3]} too closely")
            elif q[0] < p[1] + CLEARANCE:
                bad.append(f"{sid}: {p[3]} and {q[3]} head-on")
    for j, rows in passes.items():
        rows.sort()
        bad += [f"{j}: {p[1]} and {q[1]} cross too closely" for p, q in zip(rows, rows[1:]) if q[0] - p[0] < JUNCTION_GAP]
    for n, rows in stays.items():
        # Count at every arrival, the only moments when occupancy can rise.
        for at, _, tid in rows:
            here = sum(a <= at < d + PLATFORM_GAP for a, d, _ in rows)
            lost = sum(k for b0, b1, k in world.blocked.get(n, []) if b0 <= at < b1)
            already = now is not None and at < now
            if here > net.nodes[n].platforms - (0 if already else lost):
                bad.append(f"{n}: no free platform for {tid} at {at}")
    return bad
