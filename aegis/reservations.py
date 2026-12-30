"""Who holds what, and when. Answers one question fast: when is the earliest safe departure on a leg?"""
from __future__ import annotations

from collections import defaultdict

from .model import CLEARANCE, HEADWAY, JUNCTION_GAP, PLATFORM_GAP, Path, World

FOREVER = 10**9


class Reservations:
    def __init__(self, world: World):
        self.world = world
        self.tracks: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        self.junctions: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        self.stations: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))

    def add(self, tid: str, path: Path, hold_last: bool = False) -> None:
        """`hold_last` keeps the final platform indefinitely: the train is there and has no plan to leave yet."""
        net = self.world.net
        for i, v in enumerate(path.visits):
            if net.nodes[v.node].is_station:
                last = hold_last and i == len(path.visits) - 1
                self.stations[v.node][tid].append((v.arr, FOREVER if last else v.dep + PLATFORM_GAP))
            else:
                self.junctions[v.node][tid].append(v.arr)
        for sid, a, b in zip(path.segs, path.visits, path.visits[1:]):
            self.tracks[sid][tid].append((a.dep, b.arr, net.forward(sid, a.node)))

    def remove(self, tid: str) -> None:
        for table in (self.tracks, self.junctions, self.stations):
            for rows in table.values():
                rows.pop(tid, None)

    def free_platform(self, node: str) -> list[tuple[int, int]]:
        """Maximal intervals during which at least one platform is free."""
        events = []
        for rows in self.stations[node].values():
            for a, d in rows:
                events += [(a, 1), (d, -1)]
        for a, d, k in self.world.blocked.get(node, []):
            events += [(a, k), (d, -k)]
        events.sort()
        cap, count, start, out = self.world.net.nodes[node].platforms, 0, 0, []
        for t, delta in events:
            was = count < cap
            count += delta
            if was and count >= cap and t > start:
                out.append((start, t))
            elif not was and count < cap:
                start = t
        if count < cap:
            out.append((start, FOREVER))
        # Ends and starts at the same instant can split an interval; join the pieces.
        merged: list[tuple[int, int]] = []
        for a, b in out:
            if merged and merged[-1][1] >= a:
                merged[-1] = (merged[-1][0], b)
            else:
                merged.append((a, b))
        return merged

    def earliest(self, leg: list[tuple[str, bool, int, int, str | None]], t: int, latest: int) -> int | None:
        """First departure in [t, latest] that keeps every margin on every track and junction of the leg.

        `leg` rows are (segment, forward, entry offset, exit offset, junction at the exit or None).
        Each conflict rules out an interval of departure times, so jump to its end and look again.
        """
        moved = True
        while moved:
            moved = False
            for sid, fwd, o1, o2, junction in leg:
                run = o2 - o1
                for c0, c1 in self.world.closures.get(sid, ()):
                    if t + o1 < c1 and t + o2 > c0:
                        t, moved = c1 - o1, True
                for rows in self.tracks[sid].values():
                    for e, x, f in rows:
                        entry, exit_ = t + o1, t + o1 + run
                        if f == fwd:
                            # Safe if clearly ahead at both ends, or clearly behind at both ends.
                            ahead = entry + HEADWAY <= e and exit_ + HEADWAY <= x
                            behind = entry >= e + HEADWAY and exit_ >= x + HEADWAY
                            if not ahead and not behind:
                                t, moved = max(e, x - run) + HEADWAY - o1, True
                        elif entry < x + CLEARANCE and exit_ + CLEARANCE > e:
                            t, moved = x + CLEARANCE - o1, True
                if junction:
                    for passes in self.junctions[junction].values():
                        for p in passes:
                            if abs(t + o2 - p) < JUNCTION_GAP:
                                t, moved = p + JUNCTION_GAP - o2, True
                if t > latest:
                    return None
        return t
