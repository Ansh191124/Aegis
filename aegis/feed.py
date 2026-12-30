"""Where the twin hears about the world: incident feeds.

A real twin would be fed by control-centre systems: track circuits, signalling, train describers, GPS. None
of those are available here, and none are public, so `SimulatedFeed` plays their part with a random but
repeatable stream of incidents. It speaks the same event format as `POST /api/ingest`, so a real adapter only
has to produce the same dictionaries:

    {"type": "close", "at": 134000, "segment": "KOTA-RTM", "minutes": 40, "note": "signal failure"}
    {"type": "delay", "at": 134000, "train": "EX012", "minutes": 12}
    {"type": "slow",  "at": 134000, "segments": ["CNB-PRYJ"], "speed_kmh": 55, "note": "fog"}
    {"type": "block", "at": 134000, "station": "BPL", "platforms": 1, "minutes": 60}
    {"type": "lift",  "at": 134000, "segments": ["CNB-PRYJ"]}
"""
from __future__ import annotations

import random
from math import ceil
from typing import Protocol

CLOSE_CAUSES = ["signal failure", "overhead wire fault", "track defect", "level-crossing accident", "cattle on the line"]
HOLD_CAUSES = ["locomotive fault", "alarm chain pulled", "coupling fault", "waiting for crew"]


class Feed(Protocol):
    def poll(self, engine, t0: int, t1: int) -> list[dict]:
        """Events with t0 <= at < t1, in time order."""


class SimulatedFeed:
    """Incidents at fixed average rates (per hour, at intensity 1). The same seed gives the same history,
    however the clock is stepped, because each minute draws from its own generator."""

    RATES = {"close": 0.35, "delay": 1.2, "block": 0.25, "fog": 0.05, "flood": 0.015}

    def __init__(self, seed: int = 1, intensity: float = 1.0):
        self.seed, self.intensity = seed, intensity
        self.lifts: list[tuple[int, list[str]]] = []  # speed restrictions that end by themselves

    def poll(self, engine, t0: int, t1: int) -> list[dict]:
        out: list[dict] = []
        for minute in range(ceil(t0 / 60), ceil(t1 / 60)):
            at = minute * 60
            rng = random.Random(f"{self.seed}:{minute}")
            hour = at // 3600 % 24
            p = lambda k: rng.random() < self.RATES[k] * self.intensity / 60
            for due, segs in [x for x in self.lifts if x[0] <= at]:
                self.lifts.remove((due, segs))
                out.append({"type": "lift", "at": at, "segments": segs, "note": "restriction ended"})
            if p("close") and (s := self._busy_segment(engine, at, rng)):
                out.append({"type": "close", "at": at, "segment": s, "minutes": rng.choice([10, 15, 20, 30, 45, 60, 90]), "note": rng.choice(CLOSE_CAUSES)})
            if p("flood") and (s := self._busy_segment(engine, at, rng)):
                out.append({"type": "close", "at": at, "segment": s, "minutes": rng.randint(180, 420), "note": "flooding on the track"})
            if p("delay") and (t := self._running(engine, at, rng)):
                out.append({"type": "delay", "at": at, "train": t, "minutes": rng.choice([4, 6, 8, 12, 18, 25]), "note": rng.choice(HOLD_CAUSES)})
            if p("block") and (n := self._station(engine, rng)):
                out.append({"type": "block", "at": at, "station": n, "platforms": 1, "minutes": rng.choice([30, 60, 120]), "note": "platform out of use"})
            if (hour >= 23 or hour < 7) and p("fog") and (segs := self._fog_segments(engine)):
                hours = rng.randint(3, 6)
                self.lifts.append((at + hours * 3600, segs))
                out.append({"type": "slow", "at": at, "segments": segs, "speed_kmh": 55, "note": f"dense fog over the Gangetic plain, about {hours} hours"})
        return out

    # ---- picking something that matters ---------------------------------------------------

    @staticmethod
    def _running(engine, at, rng):
        ids = sorted(t for t, p in engine.plan.items() if p.visits[0].arr <= at < p.end)
        return rng.choice(ids) if ids else None

    @staticmethod
    def _busy_segment(engine, at, rng):
        """A segment some train will enter within the hour, so the incident actually bites."""
        soon = sorted({s for p in engine.plan.values() for s, a in zip(p.segs, p.visits) if at <= a.dep < at + 3600})
        return rng.choice(soon) if soon else None

    @staticmethod
    def _station(engine, rng):
        big = sorted(n.id for n in engine.net.nodes.values() if n.platforms >= 4)
        return rng.choice(big) if big else None

    @staticmethod
    def _fog_segments(engine):
        n = engine.net.nodes
        return sorted(s.id for s in engine.net.segments.values() if all((n[x].lat or 0) >= 24.5 and 76 <= (n[x].lon or 0) <= 89 for x in (s.a, s.b)))
