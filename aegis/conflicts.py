"""Where trains are being held, why, and where the plan is running with no spare time.

This reads the committed plan; it does not change it. "Conflict" here means two trains wanting the same thing
(a segment, a junction, a platform) so that one has to wait. The planner resolves every such conflict, so the
number of real collisions in a committed plan is zero by construction and is double-checked by the safety checker.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from .checker import violations
from .explain import Explainer
from .model import HEADWAY, Plan, Train, World

REASON = {"closure": "a closed track", "headway": "the train ahead (minimum gap)", "opposing": "an oncoming train on single track",
          "junction": "another train at a junction", "platform": "a full platform", "hold": "a train held up earlier", "order": "the planned running order"}


def scan(world: World, trains: dict[str, Train], plan: Plan, ex: Explainer, now: int, horizon: int = 6 * 3600) -> dict:
    end = now + horizon
    waits = [w for tid in plan for w in ex.waits(tid) if w.end > now and w.start < end]
    by_reason: Counter = Counter()
    count: Counter = Counter()
    spots: dict[str, dict] = defaultdict(lambda: {"seconds": 0, "trains": set(), "reasons": Counter()})
    for w in waits:
        by_reason[w.reason] += w.seconds
        count[w.reason] += 1
        s = spots[w.resource or w.node]
        s["seconds"] += w.seconds
        s["trains"].add(w.train)
        s["reasons"][w.reason] += w.seconds

    # Pairs of trains on one segment that run at the minimum gap: a small delay to the first one is passed straight to the second.
    tight: Counter = Counter()
    tight_pairs = 0
    for sid, uses in ex.use.items():
        for fwd in (True, False):
            u = sorted((x for x in uses if x[2] == fwd and x[1] > now and x[0] < end), key=lambda x: x[0])
            for a, b in zip(u, u[1:]):
                if min(b[0] - a[0], b[1] - a[1]) - HEADWAY <= 30:
                    tight[sid] += 1
                    tight_pairs += 1

    bad = violations(world, trains, plan, now)
    longest = sorted(waits, key=lambda w: -w.seconds)[:12]
    return {
        "window_hours": horizon // 3600, "from": now,
        "collisions_found": len(bad), "safety_problems": bad[:5],
        "waits": len(waits), "wait_minutes": round(sum(w.seconds for w in waits) / 60), "trains_held": len({w.train for w in waits}),
        "by_reason": [{"reason": r, "label": REASON.get(r, r), "minutes": round(s / 60), "count": count[r]} for r, s in by_reason.most_common()],
        "hotspots": [{"place": p, "minutes": round(v["seconds"] / 60), "trains": len(v["trains"]), "main_reason": REASON.get(v["reasons"].most_common(1)[0][0], "")}
                     for p, v in sorted(spots.items(), key=lambda kv: -kv[1]["seconds"])[:10]],
        "longest": [{"train": w.train, "where": w.node, "start": w.start, "minutes": round(w.seconds / 60), "reason": w.reason, "blocker": w.blocker, "text": w.text} for w in longest],
        "tight_pairs": tight_pairs, "tight_segments": [{"segment": s, "pairs": n} for s, n in tight.most_common(8)],
        "headway_seconds": HEADWAY,
    }
