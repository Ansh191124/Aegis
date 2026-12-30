"""The coordinator. It owns the committed plan, applies disruptions, and compares recovery proposals.

Planners only propose. Nothing becomes the plan until the checker has accepted it.
"""
from __future__ import annotations

import copy
import time
from collections import defaultdict
from dataclasses import dataclass, field

from . import checker
from .model import PLATFORM_GAP, Network, Path, Plan, Train, World
from .planner import Planner, Start
from .retime import retime

CANCELLATION_COST = 7200  # one cancelled train counts like this much delay, times its priority
REROUTE_COST = 60


@dataclass
class Outcome:
    method: str
    plan: Plan
    cancelled: list[str]
    violations: list[str]
    seconds: float
    total_delay: int = 0
    worst_delay: int = 0
    late: int = 0
    rerouted: int = 0
    cost: int = 0
    frozen: int = 0  # nothing at or before this time differs from the plan it was made from

    def summary(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "plan"}
        return {**d, "seconds": round(self.seconds, 3), "violations": len(self.violations), "cancelled": len(self.cancelled)}


@dataclass
class Engine:
    net: Network
    trains: dict[str, Train]
    now: int = 0
    log: list[dict] = field(default_factory=list)

    def __post_init__(self):
        self.world = World(self.net)
        planner = Planner(self.world)
        starts = {t: Start(None, x.depart) for t, x in self.trains.items()}
        plan, stuck = planner.plan_all(self.trains, starts, self._order(self.trains))
        self.trains = {t: x for t, x in self.trains.items() if t not in stuck}
        bad = checker.violations(self.world, self.trains, plan)
        if bad:
            raise RuntimeError(f"the first timetable is unsafe: {bad[:3]}")
        self.plan: Plan = plan
        self.baseline: Plan = plan  # the first timetable, which delays are measured against
        self.due = {t: p.end for t, p in plan.items()}
        self.cancelled: list[str] = []
        self.proposals: dict[str, Outcome] = {}
        self._record("timetable", trains=len(plan), rejected=len(stuck))

    def fork(self) -> "Engine":
        """An independent copy for what-if work. Plans and paths are immutable, so only containers are copied."""
        e = copy.copy(self)
        w = self.world
        e.world = World(w.net, dict(w.limits), {k: list(v) for k, v in w.closures.items()}, {k: list(v) for k, v in w.blocked.items()})
        e.trains, e.plan, e.log = dict(self.trains), dict(self.plan), list(self.log)
        e.cancelled, e.proposals = list(self.cancelled), dict(self.proposals)
        return e

    def absorb(self, other: "Engine", logged: int) -> None:
        """Takes the proposals `other` (a fork made when the log had `logged` entries) worked out."""
        self.proposals = dict(other.proposals)
        self.log[logged:] = other.log[logged:]  # safe to repeat: the fork only ever appends

    def _order(self, ids):
        return sorted(ids, key=lambda t: (-self.trains[t].priority, self.trains[t].depart, t))

    def _record(self, event: str, **detail):
        self.log.append({"time": self.now, "event": event, **detail})

    # ---- disruptions ----------------------------------------------------------------------

    def disrupt(self, at: int, close: dict[str, int] | None = None, delay: dict[str, int] | None = None,
                slow: dict[str, float] | None = None, block: dict[str, tuple[int, int]] | None = None, note: str | None = None) -> list[str]:
        """Applies disruptions at time `at`, and returns the conflicts they cause in the current plan.

        close: segment -> seconds; delay: train -> seconds; slow: segment -> m/s; block: station -> (platforms, seconds)

        The plan is moved to its fallback straight away: same routes, same order, everyone waits. So the
        committed plan is always safe, even if no better proposal is ever accepted.
        """
        if at < self.now:
            raise ValueError("time can't go backwards")
        for s in [*(close or {}), *(slow or {})]:
            if s not in self.net.segments:
                raise ValueError(f"unknown segment {s}")
        for t in delay or {}:
            if t not in self.plan:
                raise ValueError(f"unknown or cancelled train {t}")
        for n, (k, _) in (block or {}).items():
            if n not in self.net.nodes or k < 1:
                raise ValueError(f"can't block {k} platforms at {n}")
            taken = sum(v.node == n and v.arr <= at < v.dep + PLATFORM_GAP for p in self.plan.values() for v in p.visits)
            taken += sum(lost for b0, b1, lost in self.world.blocked.get(n, []) if b0 <= at < b1)
            if taken + k > self.net.nodes[n].platforms:
                raise ValueError(f"only {self.net.nodes[n].platforms - taken} platforms at {n} are empty now")
        self.now = at
        w = self.world
        for s, d in (close or {}).items():
            w.closures.setdefault(s, []).append((at, at + d))
        for s, v in (slow or {}).items():
            w.limits[s] = min(v, self.net.segments[s].limit)
        for n, (k, d) in (block or {}).items():
            w.blocked.setdefault(n, []).append((at, at + d, k))
        conflicts = checker.violations(w, self.trains, self.plan, at) + [f"{t}: held for {d} s" for t, d in (delay or {}).items()]
        fallback = retime(w, self.trains, self.plan, at, delay)
        self._check(fallback, "fallback")
        self.plan, self.proposals = fallback, {}
        self._record("disruption", close=close, delay=delay, slow=slow, block=block, conflicts=len(conflicts), note=note)
        return conflicts

    def advance(self, at: int) -> None:
        """Moves the present forward without any event. Proposals made after this keep everything before `at`."""
        if at < self.now:
            raise ValueError("time can't go backwards")
        if at > self.now:
            self.now, self.proposals = at, {}

    def lift(self, at: int, segments: list[str]) -> list[str]:
        """Ends speed restrictions. Trains may only get faster, so the current plan stays valid as it is."""
        if at < self.now:
            raise ValueError("time can't go backwards")
        gone = [s for s in segments if self.world.limits.pop(s, None) is not None]
        self.now = at
        if gone:
            self.proposals = {}
            self._record("lift", segments=gone)
        return gone

    def _check(self, plan: Plan, what: str):
        bad = checker.violations(self.world, self.trains, plan, self.now)
        if bad:
            self._record("rejected", method=what, reasons=bad[:5])
            raise RuntimeError(f"{what} plan is unsafe: {bad[:3]}")

    # ---- recovery -------------------------------------------------------------------------

    def starts(self) -> dict[str, Start]:
        """What can't change any more. A train that left a station is committed until the next station."""
        out = {}
        for t, p in self.plan.items():
            if p.visits[0].arr > self.now:
                out[t] = Start(None, max(self.trains[t].depart, self.now + 120))
                continue
            i = 0
            while p.visits[i].dep <= self.now and i < len(p.visits) - 1:
                i += 1
                while not self.net.nodes[p.visits[i].node].is_station:
                    i += 1
            fixed = Path(p.visits[: i + 1], p.segs[:i])
            v, tr = p.visits[i], self.trains[t]
            if i == len(p.visits) - 1:
                out[t] = Start(fixed, v.dep)
            else:
                # `held` covers a train that a disruption stopped at this platform.
                stops_here = v.node in tr.stops
                ready = max(self.now, v.arr + (120 if i == 0 else tr.dwell if stops_here else 0), tr.depart if i == 0 else 0, self.held.get(t, 0))
                out[t] = Start(fixed, ready)
        return out

    @property
    def held(self) -> dict[str, int]:
        until = {}
        for e in self.log:
            for t, d in (e.get("delay") or {}).items():
                if e["time"] == self.now or e["time"] + d > self.now:
                    until[t] = max(until.get(t, 0), e["time"] + d)
        return until

    def propose(self, method: str) -> Outcome:
        """`wait`: keep routes and order. `reroute`: search for better paths. `optimize`: CP-SAT on the best of those."""
        clock = time.perf_counter()
        cancelled: list[str] = []
        if method == "wait":
            plan = dict(self.plan)
        elif method == "reroute":
            planner, starts = Planner(self.world), self.starts()
            cost = lambda t, p: self.trains[t].priority * max(0, p.end - self.due[t]) + REROUTE_COST * (p.segs != self.plan[t].segs)
            plan = planner.improve(self.trains, starts, self.plan, cost)
            # Replanning everyone from scratch sometimes finds something quite different.
            fresh, stuck = planner.plan_all(self.trains, starts, self._replan_order(starts), retries=5)
            if not any(starts[t].path is not None for t in stuck):  # a train on the track can't be cancelled
                lost = sum(self.trains[t].priority * CANCELLATION_COST for t in stuck)
                if sum(cost(t, p) for t, p in fresh.items()) + lost < sum(cost(t, p) for t, p in plan.items()):
                    plan, cancelled = fresh, stuck
        elif method == "optimize":
            from .optimizer import optimize

            base = min((self.proposals.get(m) or self.propose(m) for m in ("wait", "reroute")), key=lambda o: o.cost)
            cancelled = base.cancelled
            plan = optimize(self.world, self.trains, self.starts(), base.plan, self.due, self.now)
        else:
            raise ValueError(f"unknown method {method}")
        out = self._score(method, plan, cancelled, time.perf_counter() - clock)
        out.frozen = self.now
        self.proposals[method] = out
        self._record("proposal", **{k: v for k, v in out.summary().items() if k != "late"})
        return out

    def _replan_order(self, starts):
        # Trains already moving go first; they have the fewest options.
        return sorted(self.plan, key=lambda t: (starts[t].path is None, -self.trains[t].priority, self.trains[t].depart, t))

    def _score(self, method, plan, cancelled, seconds) -> Outcome:
        late = {t: max(0, p.end - self.due[t]) for t, p in plan.items()}
        o = Outcome(method, plan, list(cancelled), checker.violations(self.world, self.trains, plan, self.now), seconds)
        o.total_delay, o.worst_delay = sum(late.values()), max(late.values(), default=0)
        o.late = sum(v >= 60 for v in late.values())
        o.rerouted = sum(p.segs != self.plan[t].segs for t, p in plan.items())
        o.cost = sum(self.trains[t].priority * v for t, v in late.items()) + REROUTE_COST * o.rerouted
        o.cost += sum(self.trains[t].priority * CANCELLATION_COST for t in cancelled)
        return o

    def commit(self, method: str) -> Outcome:
        """Checks the proposal again and makes it the plan. Unsafe or outdated proposals are refused."""
        o = self.proposals.get(method)
        if o is None:
            raise ValueError(f"no current proposal called {method}")
        self._check(o.plan, method)
        missing = set(self.plan) - set(o.plan)
        if missing != set(o.cancelled):
            raise RuntimeError(f"{method} silently dropped trains: {sorted(missing)[:3]}")
        for t, p in o.plan.items():  # whatever has already happened can't be rewritten
            for old, new in zip(self.plan[t].visits, p.visits):
                if old.dep <= o.frozen and (old.node, old.arr, old.dep) != (new.node, new.arr, new.dep):
                    self._record("rejected", method=method, reasons=[f"{t} would change at {old.node}, which is already past"])
                    raise RuntimeError(f"{method} would rewrite the past of {t}")
        self.plan = o.plan
        self.cancelled += o.cancelled
        self.proposals = {}
        self._record("commit", method=method, total_delay=o.total_delay, cancelled=o.cancelled)
        return o


def utilisation(plan: Plan, segments) -> dict[str, float]:
    """Share of the operating period each segment is occupied; useful for picking a critical one to close."""
    busy, end = defaultdict(int), max(p.end for p in plan.values())
    for p in plan.values():
        for s, a, b in zip(p.segs, p.visits, p.visits[1:]):
            busy[s] += b.arr - a.dep
    return {s: busy[s] / end for s in segments}
