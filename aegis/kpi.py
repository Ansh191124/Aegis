"""Numbers an operator would watch: punctuality, delay, passengers affected and how loaded each line is.

Delays are *forecasts*: how late a train is now expected to reach its last stop, compared with the first
timetable. The threshold for "on time" is a setting, because railways define punctuality differently.
"""
from __future__ import annotations

from collections import defaultdict

from .model import CLEARANCE, Plan

PRACTICAL_PER_HOUR = 12  # trains an hour one track direction carries in practice (about a 5 minute spacing)

try:  # passenger numbers exist only for the Indian scenario
    from .india import PASSENGERS
except ImportError:  # pragma: no cover
    PASSENGERS = {}


def kpis(engine, now: int, on_time: int = 600) -> dict:
    plan, due, trains = engine.plan, engine.due, engine.trains
    late = {t: max(0, p.end - due[t]) for t, p in plan.items()}
    running = [t for t, p in plan.items() if p.visits[0].arr <= now < p.end]
    arrived = sum(p.end <= now for p in plan.values())
    ahead = [t for t, p in plan.items() if p.end > now]
    kinds: dict[str, dict] = defaultdict(lambda: {"trains": 0, "late": 0, "delay": 0})
    for t, d in late.items():
        k = kinds[trains[t].kind or "-"]
        k["trains"] += 1
        k["late"] += d > on_time
        k["delay"] += d
    n = max(1, len(plan))
    return {
        "trains": len(plan),
        "running": len(running),
        "arrived": arrived,
        "cancelled": len(engine.cancelled),
        "on_time_pct": round(100 * sum(d <= on_time for d in late.values()) / n, 1),
        "late": sum(d > on_time for d in late.values()),
        "avg_delay_min": round(sum(late.values()) / n / 60, 1),
        "worst_delay_min": round(max(late.values(), default=0) / 60),
        "weighted_delay_min": round(sum(trains[t].priority * d for t, d in late.items()) / 60),
        "running_late": sum(late[t] > on_time for t in running),
        "pax_delay_hours": round(sum(PASSENGERS.get(trains[t].kind, 0) * late[t] for t in ahead) / 3600),
        "on_time_threshold_min": on_time // 60,
        "by_kind": {k: {"trains": v["trains"], "late": v["late"], "avg_delay_min": round(v["delay"] / max(1, v["trains"]) / 60, 1)} for k, v in sorted(kinds.items())},
        "delay_hist": _histogram(late.values()),
    }


def _histogram(delays) -> list[int]:
    """Counts of trains by delay: on time, 10, 30, 60, 120 min and beyond."""
    edges = [60, 600, 1800, 3600, 7200]
    out = [0] * (len(edges) + 1)
    for d in delays:
        out[sum(d >= e for e in edges)] += 1
    return out


def segment_load(plan: Plan, net, now: int, window: int = 7200) -> dict[str, dict]:
    """How busy each segment is over the next `window` seconds, against what it carries in practice.

    A one-way track is measured by trains per hour against PRACTICAL_PER_HOUR. A single track shared by both
    directions is measured by the share of time it is held. 100% means no further train fits comfortably.
    """
    entries, held, now_on = defaultdict(int), defaultdict(int), defaultdict(int)
    for p in plan.values():
        for sid, a, b in zip(p.segs, p.visits, p.visits[1:]):
            if b.arr <= now or a.dep >= now + window:
                continue
            entries[sid] += 1
            held[sid] += min(b.arr, now + window) - max(a.dep, now) + CLEARANCE
            now_on[sid] += a.dep <= now < b.arr
    out = {}
    for sid, s in net.segments.items():
        load = entries[sid] / (window / 3600 * PRACTICAL_PER_HOUR) if s.one_way else held[sid] / window
        out[sid] = {"load": round(min(1.5, load) * 100), "trains": entries[sid], "now": now_on[sid]}
    return out
