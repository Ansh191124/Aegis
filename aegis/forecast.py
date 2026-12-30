"""A learned model of the planner: predicts, in milliseconds, what a full replan would achieve.

Why it exists. Closing a segment and replanning takes the simulator one to several seconds (a lot more on a
big network). That is fine for one disruption but too slow to answer "which of the 80 segments would hurt most
if it failed, *after* we recovered as well as we can?". So we run the simulator many times on random
disruptions, record what the planner achieved, and fit a gradient-boosted model to predict it. This is a
*surrogate model*, a standard digital-twin technique.

What it is not. It predicts the planner's result, not reality. It is only as good as the simulator, it is
only valid on networks and traffic densities like the ones it was trained on, and every prediction comes with
an interval so you can see how unsure it is. `python -m aegis train` reports its error on unseen data.
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import catalog, kpi
from .engine import Engine

log = logging.getLogger("aegis.forecast")

FEATURES = [
    "duration_min", "hour", "seg_km", "seg_single", "seg_load", "seg_trains", "seg_weight",
    "detour_ratio", "detour_load", "running", "wait_delay_min", "wait_weighted_min", "wait_late", "conflicts",
]
QUANTILES = (0.1, 0.5, 0.9)


def _detour(net, sid: str, load: dict) -> tuple[float, float]:
    """How much longer is the best way round a segment, and how busy is it? Dijkstra without the segment."""
    import heapq

    s = net.segments[sid]
    banned = {k for k, o in net.segments.items() if {o.a, o.b} == {s.a, s.b}}  # the segment and its twin track
    seen, heap = {}, [(0.0, s.a, None, None)]
    while heap:
        d, n, via, came = heapq.heappop(heap)
        if n in seen:
            continue
        seen[n] = (d, via, came)
        if n == s.b:
            break
        for k, nxt in net.out[n]:
            if k not in banned:
                heapq.heappush(heap, (d + net.segments[k].length, nxt, k, n))
    if s.b not in seen:
        return 10.0, 150.0  # no way round at all
    path, n = [], s.b
    while seen[n][1]:
        path.append(seen[n][1])
        n = seen[n][2]
    return seen[s.b][0] / s.length, float(np.mean([load[k]["load"] for k in path])) if path else 0.0


def probe(engine: Engine, now: int, sid: str, minutes: int):
    """Closes `sid` on a copy and measures what waiting would cost. Returns (feature vector, the copy)."""
    load = kpi.segment_load(engine.plan, engine.net, now)
    fork = engine.fork()
    at = max(now, fork.now)
    conflicts = fork.disrupt(at, close={sid: minutes * 60})
    wait = fork.propose("wait")
    s = engine.net.segments[sid]
    ratio, dload = _detour(engine.net, sid, load)
    weight = sum(engine.trains[t].priority for t, p in engine.plan.items() if any(x == sid and a.dep < at + minutes * 60 and b.arr > at for x, a, b in zip(p.segs, p.visits, p.visits[1:])))
    row = [minutes, at % 86400 / 3600, s.length / 1000, float(not s.one_way), load[sid]["load"], load[sid]["trains"], weight, ratio, dload,
           sum(p.visits[0].arr <= at < p.end for p in engine.plan.values()), wait.total_delay / 60, wait.cost / 60, wait.late, len(conflicts)]
    return np.array(row, dtype=float), fork


# ---- collecting data ------------------------------------------------------------------------

def _collect(job: tuple) -> list[list[float]]:
    """One worker: builds a scenario and closes random segments in it. Returns feature rows plus the target."""
    network, trains, seed, n = job
    rng = random.Random(seed * 31 + trains)
    built = catalog.build(network, trains, seed)
    base = Engine(built.net, {t.id: t for t in built.services})
    rows = []
    for _ in range(n):
        now = built.start + rng.randrange(0, 20 * 3600)
        used = sorted({s for p in base.plan.values() for s, a in zip(p.segs, p.visits) if now <= a.dep < now + 3 * 3600})
        if not used:
            continue
        sid, minutes = rng.choice(used), rng.choice([10, 20, 30, 45, 60, 90, 120, 180, 240])
        x, fork = probe(base, now, sid, minutes)
        out = fork.propose("reroute")
        rows.append([*x, out.total_delay / 60])
    return rows


def collect(samples: int = 1200, workers: int = 8, network: str = "india", densities=(150, 250, 400, 550), seeds=range(1, 7)) -> np.ndarray:
    """Runs the simulator on random closures. Each scenario is reused for a few dozen of them."""
    per = max(8, samples // (len(densities) * len(seeds)))
    jobs = [(network, d, s, per) for d in densities for s in seeds]
    with ProcessPoolExecutor(workers) as pool:
        rows = [r for part in pool.map(_collect, jobs) for r in part]
    return np.array(rows, dtype=float)


# ---- fitting --------------------------------------------------------------------------------

WAIT = FEATURES.index("wait_delay_min")


@dataclass
class Surrogate:
    """Predicts the *share* of the waiting delay that a full replan leaves behind, then scales it by the exact
    waiting delay, which the simulator computes in milliseconds. Predicting the share keeps the target in a narrow
    range; predicting minutes directly fails, because a few closures cost thousands of them."""

    models: dict  # quantile -> fitted regressor of that share
    metrics: dict

    def predict(self, x: np.ndarray) -> dict:
        x = np.atleast_2d(x)
        wait = x[:, WAIT]
        share = np.sort(np.stack([np.clip(self.models[q].predict(x), 0, 1.5) for q in QUANTILES]), axis=0)  # keeps p10 <= p50 <= p90
        live = wait > 1.0  # with nothing to recover from, nothing is left
        return {k: np.where(live, share[i] * wait, 0.0) for i, k in enumerate(("p10", "p50", "p90"))}


def fit(data: np.ndarray, seed: int = 0) -> Surrogate:
    from sklearn.ensemble import GradientBoostingRegressor

    X, y = data[:, :-1], data[:, -1]
    idx = np.random.default_rng(seed).permutation(len(X))
    cut = int(len(X) * 0.8)
    tr, te = idx[:cut], idx[cut:]
    use = tr[X[tr, WAIT] > 1.0]
    share = np.clip(y[use] / X[use, WAIT], 0, 1.5)
    models = {q: GradientBoostingRegressor(loss="quantile", alpha=q, n_estimators=200, max_depth=3, learning_rate=0.05, subsample=0.8, min_samples_leaf=10, random_state=seed)
                 .fit(X[use], share) for q in QUANTILES}
    sur = Surrogate(models, {})
    p = sur.predict(X[te])
    err = np.abs(p["p50"] - y[te])
    naive = np.abs(share.mean() * np.where(X[te, WAIT] > 1.0, X[te, WAIT], 0.0) - y[te])  # "recovery always removes the same share"
    sur.metrics = {
        "samples": int(len(X)), "test_samples": int(len(te)),
        "mae_minutes": round(float(err.mean()), 1), "median_abs_error_minutes": round(float(np.median(err)), 1),
        "baseline_mae_minutes": round(float(naive.mean()), 1),
        "interval_coverage_80": round(float(np.mean((y[te] >= p["p10"] - 0.5) & (y[te] <= p["p90"] + 0.5))), 3),
        "mean_delay_minutes": round(float(y.mean()), 1),
        "mean_recovered_share": round(float(share.mean()), 3),
        "features": FEATURES,
    }
    return sur


# ---- saving and loading ---------------------------------------------------------------------

def save(sur: Surrogate, path: Path) -> None:
    import joblib

    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"models": sur.models, "metrics": sur.metrics}, path)
    meta = {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "metrics": sur.metrics}
    path.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")


def load(path: Path) -> Surrogate | None:
    """Loads a model we trained. The file is a pickle, so it is only loaded if its hash matches the one recorded
    beside it when it was saved. Never point this at a file from somewhere you do not trust."""
    path = Path(path)
    meta = path.with_suffix(".json")
    if not path.exists() or not meta.exists():
        return None
    want = json.loads(meta.read_text(encoding="utf-8")).get("sha256")
    if hashlib.sha256(path.read_bytes()).hexdigest() != want:
        return None
    import joblib

    try:
        d = joblib.load(path)
    except Exception:  # made by another scikit-learn version: the twin works without the estimates
        log.exception("the model can't be loaded; run `python -m aegis train` to make a new one")
        return None
    return Surrogate(d["models"], d["metrics"])


# ---- using it -------------------------------------------------------------------------------

def estimate(sur: Surrogate, engine: Engine, now: int, sid: str, minutes: int) -> dict:
    x, fork = probe(engine, now, sid, minutes)
    p = sur.predict(x)
    wait = float(x[WAIT])
    return {"segment": sid, "minutes": minutes, "wait_delay_min": round(wait), "recovered_delay_min": {k: round(float(v[0])) for k, v in p.items()},
            "saved_min": round(max(0.0, wait - float(p["p50"][0]))), "conflicts": int(x[FEATURES.index("conflicts")])}


def rank(sur: Surrogate, engine: Engine, now: int, minutes: int = 30, limit: int = 15) -> list[dict]:
    """Every busy segment, worst first, by the delay expected *after* the best recovery the planner can find."""
    used = sorted({s for p in engine.plan.values() for s, a in zip(p.segs, p.visits) if now <= a.dep < now + 3 * 3600})
    rows = [estimate(sur, engine, now, sid, minutes) for sid in used]
    return sorted(rows, key=lambda r: -r["recovered_delay_min"]["p50"])[:limit]
