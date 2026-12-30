"""How fragile is the current plan? Exact what-if runs on copies; nothing here changes the twin.

Each question is answered by injecting a disturbance into the plan and re-timing it, which takes tens of
milliseconds. So these are measurements, not estimates. (The trained model in forecast.py is for the
questions that cost seconds to answer, such as "how well would a full replan do?".)
"""
from __future__ import annotations

import random
import statistics

from .model import Plan
from .retime import retime


def _knock_on(before: Plan, after: Plan, held: set[str]) -> int:
    """Extra seconds of delay suffered by trains other than the ones that were held."""
    return sum(max(0, after[t].end - before[t].end) for t in before if t not in held)


def monte_carlo(engine, now: int, runs: int = 40, seed: int = 1, share: float = 0.03, mean: int = 900, horizon: int = 6 * 3600) -> dict:
    """Random small delays on `share` of the trains active soon: how much extra delay results?

    `amplification` is knock-on delay divided by delay injected: above 1, small troubles grow as they spread.
    """
    rng = random.Random(seed)
    active = sorted(t for t, p in engine.plan.items() if p.end > now and p.visits[0].arr < now + horizon)
    if not active:
        return {"runs": 0}
    totals, amps, worst = [], [], []
    for _ in range(runs):
        picked = {t: max(120, int(rng.expovariate(1 / mean))) for t in active if rng.random() < share}
        if not picked:
            continue
        after = retime(engine.world, engine.trains, engine.plan, now, picked)
        extra = _knock_on(engine.plan, after, set(picked))
        totals.append(sum(engine.trains[t].priority * max(0, after[t].end - engine.plan[t].end) for t in after))
        amps.append(extra / sum(picked.values()))
        worst.append(max(after[t].end - engine.plan[t].end for t in after))
    if not totals:
        return {"runs": 0}
    q = statistics.quantiles(totals, n=10) if len(totals) > 1 else [totals[0]] * 9
    return {
        "runs": len(totals),
        "share": share,
        "mean_delay_s": mean,
        "weighted_delay_min_p50": round(statistics.median(totals) / 60),
        "weighted_delay_min_p90": round(q[8] / 60),
        "amplification": round(statistics.mean(amps), 2),
        "worst_single_delay_min": round(max(worst) / 60),
    }


def fragile_trains(engine, now: int, seconds: int = 600, limit: int = 12, horizon: int = 6 * 3600) -> list[dict]:
    """Hold each active train in turn and measure how much delay it causes to others."""
    active = [t for t, p in engine.plan.items() if p.end > now and p.visits[0].arr < now + horizon]
    rows = []
    for t in active:
        after = retime(engine.world, engine.trains, engine.plan, now, {t: seconds})
        extra = _knock_on(engine.plan, after, {t})
        hit = sum(after[u].end > engine.plan[u].end for u in after if u != t)
        rows.append({"train": t, "kind": engine.trains[t].kind, "knock_on_min": round(extra / 60), "trains_hit": hit, "amplification": round(extra / seconds, 2)})
    return sorted(rows, key=lambda r: -r["knock_on_min"])[:limit]


def criticality(engine, now: int, minutes: int = 30, horizon: int = 3 * 3600) -> list[dict]:
    """Close each busy segment in turn for `minutes`, and measure the damage if nobody replans."""
    used = {sid for p in engine.plan.values() for sid, a in zip(p.segs, p.visits) if now <= a.dep < now + horizon}
    rows = []
    for sid in sorted(used):
        e = engine.fork()
        conflicts = e.disrupt(now, close={sid: minutes * 60})
        o = e.propose("wait")
        rows.append({"segment": sid, "conflicts": len(conflicts), "late": o.late, "delay_min": round(o.total_delay / 60), "cost": o.cost})
    return sorted(rows, key=lambda r: -r["cost"])
