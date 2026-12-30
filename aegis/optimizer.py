"""Improves a plan with OR-Tools CP-SAT: routes stay fixed, but the order and times of trains may change.

Solving a whole timetable at once is too slow, so `optimize` moves a window along the day. In each window it
frees the trains that run then, keeps every other train fixed, and solves that smaller problem exactly.
Every safety margin is a hard constraint. The input plan is always a solution, so the result is never worse.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

from ortools.sat.python import cp_model

from .model import CLEARANCE, HEADWAY, JUNCTION_GAP, PLATFORM_GAP, TURNAROUND, Path, Plan, Train, Visit, World
from .planner import Start


def optimize(world: World, trains: dict[str, Train], starts: dict[str, Start], plan: Plan, due: dict[str, int],
             now: int, passes: int = 2, group: int = 24, effort: float = 1.5) -> Plan:
    """`starts` says what can't change. `effort` limits each window in CP-SAT's machine-independent time units."""
    def cost(p):
        return sum(trains[t].priority * max(0, x.end - due[t]) for t, x in p.items())

    for _ in range(passes):
        before = cost(plan)
        order = sorted((t for t in plan if plan[t].end > now), key=lambda t: (max(now, plan[t].visits[0].dep), t))
        for i in range(0, len(order), group // 2):
            free = set(order[i : i + group])
            if any(plan[t].end > due[t] for t in free):
                new = _solve(world, trains, starts, plan, due, free, effort)
                # CP-SAT stops on a time limit and may hand back a feasible plan that is worse than the one
                # it was given. The input is always a solution, so only ever move to something no worse.
                if new is not None and cost(new) <= cost(plan):
                    plan = new
        if cost(plan) == before:
            break
    return plan


def _solve(world, trains, starts, plan, due, free, effort, swap_window=5400) -> Plan | None:
    net, m = world.net, cp_model.CpModel()
    horizon = max(p.visits[-1].dep for p in plan.values()) + 2 * 3600
    arr, dep, cost, fixed = {}, {}, [], {}
    tracks, junctions, stays = defaultdict(list), defaultdict(list), defaultdict(list)

    for t, p in plan.items():
        tr, frozen, k = trains[t], starts[t].path, 0
        if t not in free:
            fixed_until = len(p.visits)
        else:
            # The arrival at this visit is fixed, but the departure from it is not.
            fixed_until = len(frozen.visits) - 1 if frozen else -1
        fixed[t] = fixed_until
        for i, v in enumerate(p.visits):
            station, final = net.nodes[v.node].is_station, i == len(p.visits) - 1
            served = station and k < len(tr.stops) and v.node == tr.stops[k]
            k += served
            if i <= fixed_until:
                arr[t, i] = m.new_constant(v.arr)
            elif station or i == 0:
                arr[t, i] = m.new_int_var(0, horizon, "")
            if i < fixed_until:
                dep[t, i] = m.new_constant(v.dep)
            elif final:
                dep[t, i] = arr[t, i] + TURNAROUND
            elif station:
                dep[t, i] = m.new_int_var(0, horizon, "")
                if i == fixed_until or i == 0:
                    m.add(dep[t, i] >= starts[t].ready)
                if i > fixed_until:
                    m.add(dep[t, i] >= arr[t, i] + (TURNAROUND if i == 0 else tr.dwell if served else 0))
                m.add_hint(dep[t, i], v.dep)
            else:  # a junction: arrival and departure are the same moment, set by the previous departure
                arr[t, i] = m.new_int_var(0, horizon, "") if i > fixed_until else arr[t, i]
                dep[t, i] = arr[t, i]
            if i > fixed_until:
                m.add_hint(arr[t, i], v.arr)
            if i:
                sid, a = p.segs[i - 1], p.visits[i - 1]
                if i > fixed_until:
                    m.add(arr[t, i] == dep[t, i - 1] + world.run_time(tr, sid, a.node, v.node))
                    for c0, c1 in world.closures.get(sid, []):
                        before = m.new_bool_var("")
                        m.add(arr[t, i] <= c0).only_enforce_if(before)
                        m.add(dep[t, i - 1] >= c1).only_enforce_if(~before)
                tracks[sid].append((a.dep, v.arr, net.forward(sid, a.node), t, i))
            if station:
                stays[v.node].append((t, i))
            else:
                junctions[v.node].append((t, i))
        if t not in free:
            continue
        late = m.new_int_var(0, horizon, "")
        m.add(late >= arr[t, len(p.visits) - 1] - due[t])
        m.add_hint(late, max(0, p.end - due[t]))
        cost.append(tr.priority * late)

    def is_fixed(t, i):
        return i <= fixed[t]

    for rows in tracks.values():
        rows.sort()
        for (e0, x0, f0, t, i), (e1, x1, f1, u, j) in combinations(rows, 2):
            if t == u or (is_fixed(t, i) and is_fixed(u, j)):
                continue

            def after(first, second, same, lit=None):
                (a, ai), (b, bi) = first, second
                rules = [dep[b, bi - 1] >= dep[a, ai - 1] + HEADWAY, arr[b, bi] >= arr[a, ai] + HEADWAY] if same else [dep[b, bi - 1] >= arr[a, ai] + CLEARANCE]
                for r in rules:
                    c = m.add(r)
                    if lit is not None:
                        c.only_enforce_if(lit)

            if e1 - x0 > swap_window:
                after((t, i), (u, j), f0 == f1)
            else:
                keep = m.new_bool_var("")
                m.add_hint(keep, True)
                after((t, i), (u, j), f0 == f1, keep)
                after((u, j), (t, i), f0 == f1, ~keep)
    for rows in junctions.values():
        if all(is_fixed(t, i) for t, i in rows):
            continue
        m.add_no_overlap([m.new_fixed_size_interval_var(arr[r], JUNCTION_GAP, "") for r in rows])
    for n, rows in stays.items():
        if not any(t in free for t, _ in rows):
            continue
        boxes, need = [], []
        for t, i in rows:
            if t not in free:
                v = plan[t].visits[i]
                boxes.append(m.new_fixed_size_interval_var(v.arr, v.dep - v.arr + PLATFORM_GAP, ""))
                need.append(1)
                continue
            size = m.new_int_var(PLATFORM_GAP, horizon, "")
            end = m.new_int_var(0, 2 * horizon, "")
            boxes.append(m.new_interval_var(arr[t, i], size, end, ""))
            m.add(end == dep[t, i] + PLATFORM_GAP)
            v = plan[t].visits[i]
            m.add_hint(size, v.dep - v.arr + PLATFORM_GAP)
            m.add_hint(end, v.dep + PLATFORM_GAP)
            need.append(1)
        for b0, b1, lost in world.blocked.get(n, []):
            boxes.append(m.new_fixed_size_interval_var(b0, b1 - b0, ""))
            need.append(lost)
        m.add_cumulative(boxes, need, net.nodes[n].platforms)

    m.minimize(sum(cost))
    solver = cp_model.CpSolver()
    # One worker and a deterministic limit: the same input gives the same plan on every machine.
    solver.parameters.max_deterministic_time = effort
    solver.parameters.num_workers = 1
    solver.parameters.random_seed = 1
    if solver.solve(m) not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return {
        t: Path(tuple(Visit(v.node, solver.value(arr[t, i]), solver.value(dep[t, i])) for i, v in enumerate(p.visits)), p.segs)
        for t, p in plan.items()
    }
