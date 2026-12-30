"""The digital twin: a model of the network that keeps pace with a clock, hears about incidents, works out
recoveries in the background, and shows an operator what it would do. A person decides.

    sense        feed.py / POST /api/ingest   incidents arrive as events
    mirror       engine.py                    every event updates the one committed plan, always safe
    predict      resilience.py, forecast.py   what will go wrong next, and how bad a closure would be
    decide       engine.propose()             wait, reroute and optimize, worked out on a copy
    verify       checker.py                   nothing becomes the plan unless it passes
    explain      explain.py                   why is this train late

One rule keeps the live loop correct. Solving takes seconds, and the world may change in the meantime, so a
background job works on a *fork* of the engine and its result is thrown away if anything changed since the fork
(`version`). A plan is also only accepted if it leaves everything up to its freeze time exactly as it was.
"""
from __future__ import annotations

import logging
import threading
import time
from collections import Counter
from collections.abc import Callable

from . import catalog, kpi, resilience
from .config import Settings
from .engine import Engine
from .explain import Explainer, hm
from .feed import Feed, SimulatedFeed
from .journal import Journal

log = logging.getLogger("aegis.twin")
METHODS = ("wait", "reroute", "optimize")
LEAD = 900  # seconds of simulated time between "now" and where a proposal may start changing things


class Twin:
    def __init__(self, settings: Settings | None = None, network: str = "india", trains: int = 400, seed: int = 1,
                 columns: int = 7, journal: Journal | None = None, record: bool = True):
        self.settings = settings or Settings()
        self.lock = threading.RLock()
        self.params = {"network": network, "trains": trains, "seed": seed, "columns": columns}
        self.built = catalog.build(network, trains, seed, columns)
        self.engine = Engine(self.built.net, {t.id: t for t in self.built.services})
        self.clock: float = self.built.start
        self.speed, self.playing = 180.0, False
        self.live, self.feed, self.intensity = False, None, 1.0
        self.auto_advise, self.autopilot = True, False
        self.version = self.rev = 0  # `version` changes when the plan or world does; `rev` on anything visible
        self.job: dict = {"id": 0, "status": "idle", "done": [], "error": None}
        self.listeners: list[Callable[[dict], None]] = []
        self.stats: Counter = Counter()
        self.journal, self._dirty, self._cache = journal, False, {}
        if journal and record:
            journal.start(self.params)

    # ---- restoring -----------------------------------------------------------------------

    @classmethod
    def restore(cls, settings: Settings, journal: Journal) -> "Twin | None":
        """Rebuilds the twin from its journal, or returns None if there is none or it no longer replays."""
        records = journal.read()
        if not records or records[0].get("op") != "scenario":
            return None
        head = records[0]
        try:
            twin = cls(settings, head["network"], head["trains"], head["seed"], head.get("columns", 7), journal, record=False)
            for r in records[1:]:
                twin._replay(r)
            twin.journal = journal
            twin.stats["restored_records"] = len(records)
            return twin
        except Exception:
            log.exception("journal could not be replayed; starting a new twin")
            journal.discard()
            return None

    def _replay(self, r: dict) -> None:
        op = r["op"]
        if op == "disrupt":
            keep = {k: r.get(k) for k in ("close", "delay", "slow", "note")}
            block = {n: tuple(v) for n, v in (r.get("block") or {}).items()} or None
            self.disrupt(at=r["at"], block=block, source=r.get("source", "replay"), replay=True, **keep)
        elif op == "lift":
            self.lift(r["segments"], at=r["at"], replay=True)
        elif op == "commit":
            fork, logged = self.engine.fork(), len(self.engine.log)
            fork.advance(max(r["frozen"], fork.now))
            for m in METHODS:
                fork.propose(m)
                if m == r["method"]:
                    break
            self.engine.absorb(fork, logged)
            self.commit(r["method"], replay=True)
        else:
            raise ValueError(f"unknown journal record {op!r}")

    # ---- notifications -------------------------------------------------------------------

    def _changed(self, reason: str, **extra) -> None:
        self.rev += 1
        msg = {"type": "changed", "rev": self.rev, "version": self.version, "reason": reason, **extra}
        for fn in list(self.listeners):
            try:
                fn(msg)
            except Exception:  # a broken listener must not stop the twin
                log.exception("listener failed")

    def _record(self, rec: dict) -> None:
        if self.journal:
            self.journal.append({k: v for k, v in rec.items() if v is not None})

    # ---- the clock -----------------------------------------------------------------------

    @property
    def horizon(self) -> int:
        key = ("horizon", self.version)
        if key not in self._cache:
            self._cache[key] = max(p.end for p in self.engine.plan.values())
        return self._cache[key]

    def play(self, playing: bool | None = None, speed: float | None = None) -> None:
        with self.lock:
            if speed is not None:
                self.speed = max(1.0, min(3600.0, float(speed)))
            if playing is not None:
                self.playing = bool(playing) and self.clock < self.horizon
            self._changed("clock")

    def go_live(self, on: bool, seed: int | None = None, intensity: float | None = None) -> None:
        """Turns the simulated incident feed on or off. It stands in for real data sources."""
        with self.lock:
            self.live = on
            if on:
                self.feed = SimulatedFeed(seed if seed is not None else self.params["seed"], intensity or self.intensity)
                self.intensity = intensity or self.intensity
                self.playing = True
            self._changed("live")

    def use_feed(self, feed: Feed | None) -> None:
        """Plugs in any other source of incidents. See feed.py for the event format."""
        with self.lock:
            self.feed, self.live = feed, feed is not None

    def tick(self, wall_seconds: float) -> None:
        """Moves the clock on by `wall_seconds` of real time and applies whatever the feed reports."""
        with self.lock:
            if self.playing:
                self.advance_to(min(self.clock + wall_seconds * self.speed, self.horizon))
                if self.clock >= self.horizon:
                    self.playing = False
                    self._changed("clock")

    def advance_to(self, t: float) -> None:
        with self.lock:
            while self.clock < t:
                step = min(t, self.clock + 600)  # events are drawn ten minutes at a time, from the current plan
                events = self.feed.poll(self.engine, int(self.clock), int(step)) if self.live and self.feed else []
                self.clock = step
                for ev in events:
                    self.apply_event(ev, "feed")

    # ---- changes to the world ------------------------------------------------------------

    def disrupt(self, at: int | None = None, close=None, delay=None, slow=None, block=None, note=None,
                source: str = "operator", replay: bool = False) -> list[str]:
        """Applies a disruption at `at` (default: now). A time after the clock moves the clock there."""
        with self.lock:
            at = int(self.clock) if at is None else int(at)
            conflicts = self.engine.disrupt(at, close=close, delay=delay, slow=slow, block=block, note=note)
            self.clock = max(self.clock, at)
            self.version += 1
            self._record({"op": "disrupt", "at": at, "close": close, "delay": delay, "slow": slow, "block": block, "note": note, "source": source})
            self.stats["disruptions"] += 1
            self.stats[f"source_{source}"] += 1
            self._changed("disruption", conflicts=len(conflicts), note=note)
            if not replay:
                self._advise_soon()
            return conflicts

    def lift(self, segments: list[str], at: int | None = None, replay: bool = False) -> list[str]:
        with self.lock:
            at = max(self.engine.now, int(self.clock) if at is None else int(at))
            gone = self.engine.lift(at, list(segments))
            if gone:
                self.version += 1
                self._record({"op": "lift", "at": at, "segments": gone})
                self._changed("lift")
            return gone

    def apply_event(self, ev: dict, source: str = "operator") -> dict:
        """One incident in the format of feed.py. Returns what happened, never raises for a bad event."""
        try:
            with self.lock:
                kind = ev["type"]
                at = max(self.engine.now, int(ev["at"]) if ev.get("at") is not None else int(self.clock))
                note = ev.get("note")
                if kind == "close":
                    out = self.disrupt(at, close={ev["segment"]: int(ev["minutes"]) * 60}, note=note, source=source)
                elif kind == "delay":
                    out = self.disrupt(at, delay={ev["train"]: int(ev["minutes"]) * 60}, note=note, source=source)
                elif kind == "slow":
                    v = float(ev["speed_kmh"]) / 3.6
                    out = self.disrupt(at, slow={s: v for s in ev["segments"]}, note=note, source=source)
                elif kind == "block":
                    out = self.disrupt(at, block={ev["station"]: (int(ev.get("platforms", 1)), int(ev["minutes"]) * 60)}, note=note, source=source)
                elif kind == "lift":
                    out = self.lift(ev["segments"], at)
                else:
                    raise ValueError(f"unknown event type {kind!r}")
            self.stats["events_applied"] += 1
            return {"applied": True, "conflicts": len(out) if kind != "lift" else 0, "event": ev}
        except (KeyError, ValueError, TypeError) as err:
            self.stats["events_ignored"] += 1
            log.info("event ignored: %s (%s)", ev, err)
            return {"applied": False, "error": str(err), "event": ev}

    # ---- advice, worked out in the background ---------------------------------------------

    def _advise_soon(self) -> None:
        if self.auto_advise:
            self.advise()

    def advise(self) -> dict:
        """Starts working out wait, reroute and optimize. Returns at once; progress arrives through `job`."""
        with self.lock:
            if self.job["status"] == "running":
                self._dirty = True
                return dict(self.job)
            lead = LEAD if not self.playing else max(LEAD, int(self.speed * 10))
            frozen = max(self.engine.now, int(self.clock) + (lead if self.playing else 0))
            fork, logged = self.engine.fork(), len(self.engine.log)
            fork.advance(frozen)
            self.job = {"id": self.job["id"] + 1, "status": "running", "done": [], "error": None, "frozen": frozen}
            threading.Thread(target=self._work, args=(self.job["id"], fork, logged, self.version), daemon=True, name="aegis-advise").start()
            self._changed("job")
            return dict(self.job)

    def _work(self, jid: int, fork: Engine, logged: int, v0: int) -> None:
        try:
            for m in METHODS:
                o = fork.propose(m)
                with self.lock:
                    if self.version != v0 or self.job["id"] != jid:
                        if self.job["id"] == jid:
                            self.job["status"] = "stale"
                            self._changed("job")
                        return
                    self.engine.absorb(fork, logged)
                    self.job["done"].append(m)
                    self.stats["solve_seconds"] += o.seconds
                    self._changed("proposals")
            with self.lock:
                if self.job["id"] == jid:
                    self.job["status"] = "done"
                    self.stats["advice_runs"] += 1
                    self._changed("job")
                    if self.autopilot:
                        self._autopilot()
        except Exception as err:
            log.exception("advice failed")
            with self.lock:
                if self.job["id"] == jid:
                    self.job.update(status="failed", error=str(err))
                    self._changed("job")
        finally:
            with self.lock:
                if self._dirty and self.job["status"] != "running":
                    self._dirty = False
                    self.advise()

    def _autopilot(self) -> None:
        """Opt-in: accepts the cheapest plan that passed the safety check. Off by default; a person decides."""
        safe = [o for o in self.engine.proposals.values() if not o.violations]
        if safe:
            best = min(safe, key=lambda o: o.cost)
            if best.method != "wait":
                try:
                    self.commit(best.method)
                    self.stats["autopilot_commits"] += 1
                except (ValueError, RuntimeError) as err:
                    log.info("autopilot declined: %s", err)

    def wait_for_advice(self, timeout: float = 120.0) -> dict:
        """Blocks until the running job ends. For scripts and the synchronous API; the UI never needs it."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                if self.job["status"] != "running":
                    return dict(self.job)
            time.sleep(0.05)
        return dict(self.job)

    def commit(self, method: str, replay: bool = False):
        with self.lock:
            o = self.engine.proposals.get(method)
            if o is None:
                raise ValueError(f"no current proposal called {method}")
            if not replay and self.clock > o.frozen:
                raise ValueError(f"these plans start changing things at {hm(o.frozen)} but it is now {hm(int(self.clock))}; compare plans again")
            out = self.engine.commit(method)
            self.version += 1
            self._record({"op": "commit", "method": method, "frozen": o.frozen})
            self.stats["commits"] += 1
            self._changed("commit", method=method)
            return out

    # ---- reading ---------------------------------------------------------------------------

    def explainer(self) -> Explainer:
        key = ("explainer", self.version)
        with self.lock:
            if key not in self._cache:
                holds: dict[str, list] = {}
                for e in self.engine.log:
                    for t, d in (e.get("delay") or {}).items():
                        holds.setdefault(t, []).append((e["time"], d))
                self._cache = {k: v for k, v in self._cache.items() if k[1] == self.version}
                self._cache[key] = Explainer(self.engine.world, self.engine.trains, self.engine.plan, holds)
            return self._cache[key]

    def conflicts(self, horizon: int = 6 * 3600) -> dict:
        from . import conflicts

        key = ("conflicts", self.version, int(self.clock) // 300, horizon)
        with self.lock:
            if key not in self._cache:
                e = self.engine
                self._cache[key] = conflicts.scan(e.world, e.trains, e.plan, self.explainer(), int(self.clock), horizon)
            return self._cache[key]

    def train(self, tid: str) -> dict:
        with self.lock:
            e = self.engine
            if tid not in e.plan:
                raise KeyError(tid)
            p, base, tr = e.plan[tid], e.baseline[tid], e.trains[tid]
            unused: dict[str, list] = {}
            for v in base.visits:
                unused.setdefault(v.node, []).append(v)
            rows = []
            for v in p.visits:
                node = e.net.nodes[v.node]
                old = unused.get(v.node, []).pop(0) if unused.get(v.node) else None
                rows.append({"node": v.node, "name": node.name or v.node, "station": node.is_station, "arr": v.arr, "dep": v.dep,
                             "planned_arr": old.arr if old else None, "delay": v.arr - old.arr if old else None})
            return {"id": tid, "kind": tr.kind, "name": tr.name, "priority": tr.priority, "stops": tr.stops, "rows": rows,
                    "delay": max(0, p.end - e.due[tid]), "rerouted": p.segs != base.segs, **self.explainer().explain(tid, e.due[tid])}

    def state(self) -> dict:
        with self.lock:
            e, b = self.engine, self.built
            now = int(self.clock)
            load = kpi.segment_load(e.plan, e.net, now)
            return {
                "version": self.version, "rev": self.rev, "now": e.now, "clock": now, "speed": self.speed, "playing": self.playing,
                "live": self.live, "auto_advise": self.auto_advise, "autopilot": self.autopilot, "job": dict(self.job),
                "scenario": {**self.params, "label": b.label, "geo": b.geo, "start": b.start, "horizon": self.horizon},
                "nodes": [n.__dict__ for n in e.net.nodes.values()],
                "segments": [s.__dict__ for s in e.net.segments.values()],
                "trains": {t: {"priority": x.priority, "due": e.due[t], "kind": x.kind, "name": x.name} for t, x in e.trains.items()},
                "plan": {t: {"segs": p.segs, "visits": [(v.node, v.arr, v.dep) for v in p.visits]} for t, p in e.plan.items()},
                "closures": e.world.closures, "blocked": e.world.blocked, "limits": e.world.limits, "cancelled": e.cancelled,
                "load": load, "busiest": max(load, key=lambda s: load[s]["trains"]),
                "kpi": kpi.kpis(e, now, self.settings.on_time_seconds),
                "proposals": [o.summary() for o in e.proposals.values()],
                "log": e.log[-80:], "stats": dict(self.stats),
            }

    # ---- analysis on copies ----------------------------------------------------------------

    def _fork(self) -> tuple[Engine, int, int]:
        with self.lock:
            return self.engine.fork(), max(int(self.clock), self.engine.now), self.version

    def _cached(self, key: str, fn):
        """Analysis results stay valid until the plan or world changes."""
        with self.lock:
            hit = self._cache.get((key, self.version))
        if hit is not None:
            return hit
        fork, now, v = self._fork()
        out = fn(fork, now)
        with self.lock:
            if v == self.version:
                self._cache[(key, v)] = out
        return out

    def resilience(self) -> dict:
        return self._cached("resilience", lambda e, now: {"monte_carlo": resilience.monte_carlo(e, now), "fragile": resilience.fragile_trains(e, now)})

    def criticality(self, minutes: int = 30) -> list[dict]:
        return self._cached(f"criticality{minutes}", lambda e, now: resilience.criticality(e, now, minutes))
