"""Keeps every route and the order at every resource, and only moves times.

This is what happens if nobody intervenes: trains queue behind the disruption. It is the baseline, and also
the fallback, because it always exists. The order comes from a valid plan, so "waits for" has no cycle.
"""
from __future__ import annotations

from collections import defaultdict

from .model import CLEARANCE, HEADWAY, JUNCTION_GAP, PLATFORM_GAP, TURNAROUND, Path, Plan, Train, Visit, World


def platforms(world: World, plan: Plan, now: int) -> tuple[dict[tuple[str, int], int], dict[str, list[tuple[int, int, int]]]]:
    """Gives every stay and every blockage a platform number, first come first served.

    Returns {(train, visit index): platform} and {station: [(from, until, blocked platform)]}. Blockages that
    start `now` take platforms that are empty at that moment; `plan` was made without knowing about them.
    """
    stays, out, blocks = defaultdict(list), {}, defaultdict(list)
    for t, p in plan.items():
        for i, v in enumerate(p.visits):
            if world.net.nodes[v.node].is_station:
                stays[v.node].append((v.arr, v.dep + PLATFORM_GAP, t, i))
    for n, rows in world.blocked.items():
        stays[n] += [(b0, b1, "", k) for b0, b1, lost in rows if b0 < now for k in range(lost)]
    for n, rows in stays.items():
        free_at = [0] * world.net.nodes[n].platforms
        used = {k: False for k in range(len(free_at))}
        for a, d, t, i in sorted(rows):
            k = next(k for k in range(len(free_at)) if free_at[k] <= a)
            free_at[k] = d
            used[k] |= a <= now < d
            if t:
                out[t, i] = k
            else:
                blocks[n].append((a, d, k))
        empty = [k for k in used if not used[k]]
        for b0, b1, lost in world.blocked.get(n, []):
            if b0 == now:
                blocks[n] += [(b0, b1, empty.pop()) for _ in range(lost)]
    return out, blocks


def retime(world: World, trains: dict[str, Train], plan: Plan, now: int = 0, delays: dict[str, int] | None = None) -> Plan:
    """New times for everything after `now`. `delays[train]` holds a train where it is for that many seconds."""
    net, delays = world.net, delays or {}
    # Events: (train, visit, "a" or "d"). A junction has one event, because arrival and departure coincide.
    ev = lambda t, i, k: (t, i, k if net.nodes[plan[t].visits[i].node].is_station else "a")
    pred, succ, indeg = defaultdict(list), defaultdict(list), defaultdict(int)
    planned = {}

    def edge(a, b, gap):
        if a != b:
            pred[b].append((a, gap))
            succ[a].append(b)
            indeg[b] += 1

    tracks, junctions, plats = defaultdict(list), defaultdict(list), defaultdict(list)
    assigned, blocks = platforms(world, plan, now)
    for t, p in plan.items():
        tr, k = trains[t], 0
        for i, v in enumerate(p.visits):
            planned[ev(t, i, "a")] = v.arr
            planned[ev(t, i, "d")] = v.dep
            if net.nodes[v.node].is_station:
                served = k < len(tr.stops) and v.node == tr.stops[k]
                k += served
                stay = TURNAROUND if i in (0, len(p.visits) - 1) else tr.dwell if served else 0
                edge(ev(t, i, "a"), ev(t, i, "d"), stay)
                plats[v.node, assigned[t, i]].append((v.arr, t, i))
            else:
                junctions[v.node].append((v.arr, t, i))
            if i:
                sid, prev = p.segs[i - 1], p.visits[i - 1]
                run = v.arr - prev.dep if prev.dep < now else world.run_time(tr, sid, prev.node, v.node)
                edge(ev(t, i - 1, "d"), ev(t, i, "a"), run)
                tracks[sid].append((prev.dep, v.arr, net.forward(sid, prev.node), t, i))
    for rows in tracks.values():
        rows.sort()
        for (_, _, f, t, i), (_, _, g, u, j) in zip(rows, rows[1:]):
            if f == g:
                edge(ev(t, i - 1, "d"), ev(u, j - 1, "d"), HEADWAY)
                edge(ev(t, i, "a"), ev(u, j, "a"), HEADWAY)
            else:
                edge(ev(t, i, "a"), ev(u, j - 1, "d"), CLEARANCE)
    for rows in junctions.values():
        rows.sort()
        for (_, t, i), (_, u, j) in zip(rows, rows[1:]):
            edge(ev(t, i, "a"), ev(u, j, "a"), JUNCTION_GAP)
    for rows in plats.values():
        rows.sort()
        for (_, t, i), (_, u, j) in zip(rows, rows[1:]):
            edge(ev(t, i, "d"), ev(u, j, "a"), PLATFORM_GAP)

    # Where each delayed train is held: the first event it has not completed yet.
    held = {}
    for t in delays:
        if t in plan:
            for i in range(len(plan[t].visits)):
                for k in "ad":
                    e = ev(t, i, k)
                    if t not in held and planned[e] >= now and e != ev(t, 0, "a"):
                        held[t] = e
    time, ready = {}, sorted(e for e in planned if indeg[e] == 0)
    done = 0
    while ready:
        e = ready.pop()
        t, i, k = e
        v = plan[t].visits[i]
        if planned[e] < now:
            time[e] = planned[e]  # history can't change
        else:
            x = max([now if (t, i) != (t, 0) else 0] + [time[a] + gap for a, gap in pred[e]])
            leaving = k == "d" or not net.nodes[v.node].is_station
            if i == 0 and k == "a":
                x = max(x, trains[t].depart - TURNAROUND)
            if i == 0 and k == "d":
                x = max(x, trains[t].depart)
            if held.get(t) == e:
                x = max(x, planned[e]) + delays[t]
            if leaving and i < len(plan[t].segs):
                sid = plan[t].segs[i]
                for c0, c1 in sorted(world.closures.get(sid, [])):
                    if c0 <= x < c1:
                        x = c1
            if k == "a" and net.nodes[v.node].is_station:
                for b0, b1, platform in sorted(blocks.get(v.node, [])):
                    if b0 <= x < b1 and assigned[t, i] == platform:
                        x = b1
            time[e] = x
        done += 1
        for s in succ[e]:
            indeg[s] -= 1
            if indeg[s] == 0:
                ready.append(s)
    if done != len(planned):
        raise RuntimeError("circular wait: the plan passed in was not valid")
    return {
        t: Path(tuple(Visit(v.node, time[ev(t, i, "a")], time[ev(t, i, "d")]) for i, v in enumerate(p.visits)), p.segs)
        for t, p in plan.items()
    }
