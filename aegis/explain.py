"""Why is this train late? Finds the rule that forced each wait, then follows the blame back to a root cause.

A plan is a set of times. A train waits at a station when it leaves later than it had to. Every wait is held
in place by something: a closed segment, the train ahead, a train coming the other way on single track, a
busy junction or a full platform. That something is a *tight* constraint: the margin is used up exactly.
Finding it needs only the finished plan, so this works for any plan, whichever planner made it.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass

from .model import CLEARANCE, HEADWAY, JUNCTION_GAP, PLATFORM_GAP, TURNAROUND, Plan, Train, World

MIN_WAIT = 60  # shorter waits are not worth explaining


def hm(t: int) -> str:
    return f"{t % 86400 // 3600:02}:{t % 3600 // 60:02}"


@dataclass
class Wait:
    train: str
    node: str  # where the train stood
    start: int
    end: int
    reason: str  # closure, headway, opposing, junction, platform, hold, order
    blocker: str | None  # the other train, if there is one
    resource: str  # segment, junction or station involved
    text: str

    @property
    def seconds(self) -> int:
        return self.end - self.start


class Explainer:
    def __init__(self, world: World, trains: dict[str, Train], plan: Plan, holds: dict[str, list[tuple[int, int]]] | None = None):
        self.world, self.trains, self.plan, self.holds = world, trains, plan, holds or {}
        net = world.net
        self.use: dict[str, list] = defaultdict(list)  # segment -> (dep, arr, forward, train)
        self.cross: dict[str, list] = defaultdict(list)  # junction -> (time, train)
        self.stay: dict[str, list] = defaultdict(list)  # station -> (arr, dep, train)
        for tid, p in plan.items():
            for v in p.visits:
                (self.stay if net.nodes[v.node].is_station else self.cross)[v.node].append((v.arr, v.dep, tid) if net.nodes[v.node].is_station else (v.arr, tid))
            for sid, a, b in zip(p.segs, p.visits, p.visits[1:]):
                self.use[sid].append((a.dep, b.arr, net.forward(sid, a.node), tid))
        self._cache: dict[str, list[Wait]] = {}

    # ---- waits of one train ---------------------------------------------------------------

    def waits(self, tid: str) -> list[Wait]:
        if tid in self._cache:
            return self._cache[tid]
        net, p, tr = self.world.net, self.plan[tid], self.trains[tid]
        out, k = [], 0
        for i, v in enumerate(p.visits[:-1]):
            if net.nodes[v.node].is_station:
                served = k < len(tr.stops) and v.node == tr.stops[k]
                k += served
                need = TURNAROUND if i == 0 else tr.dwell if served else 0
                start = v.arr + need
                if i == 0:
                    start = max(start, tr.depart)  # leaving at the timetabled time is not a wait
                if v.dep - start >= MIN_WAIT:
                    out.append(self._cause(tid, i, start, v.dep))
            nxt = p.visits[i + 1]
            over = nxt.arr - v.dep - self.world.run_time(tr, p.segs[i], v.node, nxt.node)
            if over >= MIN_WAIT:
                out.append(self._slowed(tid, i, v.dep, nxt.arr))
        self._cache[tid] = out
        return out

    def _slowed(self, tid: str, i: int, start: int, end: int) -> Wait:
        """A train that takes longer than its fastest run on a segment is held up by what is at the far end."""
        p, net = self.plan[tid], self.world.net
        v, sid, nxt = p.visits[i], p.segs[i], p.visits[i + 1]
        fwd, mins = net.forward(sid, v.node), (end - start) // 60

        def wait(reason, blocker, resource, why):
            return Wait(tid, v.node, start, end, reason, blocker, resource, f"{tid} was slowed for {mins} min on {sid}: {why}")

        for e, x, f, u in self.use[sid]:
            if u != tid and f == fwd and end == x + HEADWAY:
                return wait("headway", u, sid, f"it could not get closer to {u} ahead of it")
        if not net.nodes[nxt.node].is_station:
            for t, u in self.cross[nxt.node]:
                if u != tid and end == t + JUNCTION_GAP:
                    return wait("junction", u, nxt.node, f"junction {nxt.node} was busy with {u}")
        else:
            for a, d, u in self.stay[nxt.node]:
                if u != tid and end == d + PLATFORM_GAP:
                    return wait("platform", u, nxt.node, f"no platform was free at {nxt.node} until {u} left")
        return wait("hold", None, sid, "it was held by an incident")

    def _cause(self, tid: str, i: int, start: int, end: int) -> Wait:
        p, net, w = self.plan[tid], self.world.net, self.world
        v, sid = p.visits[i], p.segs[i]
        fwd = net.forward(sid, v.node)
        nxt = p.visits[i + 1]
        mins = (end - start) // 60

        def wait(reason, blocker, resource, why):
            return Wait(tid, v.node, start, end, reason, blocker, resource, f"{tid} waited {mins} min at {v.node}: {why}")

        for c0, c1 in w.closures.get(sid, []):
            if end == c1:
                return wait("closure", None, sid, f"{sid} is closed until {hm(c1)}")
        for e, x, f, u in self.use[sid]:
            if u == tid:
                continue
            if f == fwd and (end == e + HEADWAY or nxt.arr == x + HEADWAY):
                return wait("headway", u, sid, f"it follows {u} on {sid} at the minimum headway")
            if f != fwd and end == x + CLEARANCE:
                return wait("opposing", u, sid, f"{sid} is single track and {u} was coming the other way")
        if not net.nodes[nxt.node].is_station:
            for t, u in self.cross[nxt.node]:
                if u != tid and nxt.arr == t + JUNCTION_GAP:
                    return wait("junction", u, nxt.node, f"junction {nxt.node} was busy with {u}")
        else:
            for a, d, u in self.stay[nxt.node]:
                if u != tid and nxt.arr == d + PLATFORM_GAP:
                    return wait("platform", u, nxt.node, f"no platform was free at {nxt.node} until {u} left")
        for t0, d in self.holds.get(tid, []):
            if t0 <= end <= t0 + d + HEADWAY:
                return wait("hold", None, v.node, "it was held by an incident")
        return wait("order", None, sid, "it waited for its turn in the plan")

    # ---- the chain ------------------------------------------------------------------------

    def chain(self, tid: str, depth: int = 5) -> list[Wait]:
        """The biggest wait of `tid`, then the biggest wait of whoever caused it, and so on to a root cause."""
        out, seen = [], set()
        before = 10**12
        while tid and tid not in seen and len(out) < depth:
            seen.add(tid)
            ws = [x for x in self.waits(tid) if x.start < before]
            if not ws:
                break
            top = max(ws, key=lambda x: x.seconds)
            out.append(top)
            tid, before = top.blocker, top.end
        return out

    def explain(self, tid: str, due: int) -> dict:
        ws = sorted(self.waits(tid), key=lambda x: -x.seconds)
        return {
            "train": tid,
            "delay": max(0, self.plan[tid].end - due),
            "waits": [{**asdict(x), "seconds": x.seconds} for x in ws[:6]],
            "chain": [{**asdict(x), "seconds": x.seconds} for x in self.chain(tid)],
        }
