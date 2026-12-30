import random
from dataclasses import replace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aegis import checker, scenario
from aegis.engine import Engine, utilisation
from aegis.model import HEADWAY, Network, Node, Path, Profile, Segment, Train, Visit, World
from aegis.naive import cycle, dispatch
from aegis.optimizer import optimize
from aegis.planner import Planner, Start
from aegis.replay import replay
from aegis.reservations import Reservations
from aegis.retime import retime


def engine(trains=60, seed=1, columns=7):
    net = scenario.network(columns, seed)
    return Engine(net, {t.id: t for t in scenario.trains(net, trains, seed)})


def two_stations(platforms=2, one_way=False):
    net = Network({"A": Node("A", 0, 0, platforms), "B": Node("B", 1, 0, platforms)}, {"s": Segment("s", "A", "B", 5000, 30.0, one_way)})
    t = lambda i, *stops: Train(i, 1, 30.0, 0.5, stops, 30, 1000)
    return World(net), {"up": t("up", "A", "B"), "down": t("down", "B", "A"), "up2": t("up2", "A", "B")}


def path(a, b, dep, run=300):
    return Path((Visit(a, dep - 120, dep), Visit(b, dep + run, dep + run + 120)), ("s",))


# ---- the checker must reject every kind of unsafe plan ------------------------------------

def test_checker_accepts_safe_and_rejects_unsafe_plans():
    w, tr = two_stations()
    ok = {"up": path("A", "B", 1000), "down": path("B", "A", 1400)}
    assert checker.violations(w, tr, ok) == []
    find = lambda plan, word: any(word in v for v in checker.violations(w, tr, plan))
    assert find({"up": path("A", "B", 1000), "down": path("B", "A", 1200)}, "head-on")
    assert find({"up": path("A", "B", 1000), "up2": path("A", "B", 1000 + HEADWAY - 1)}, "closely")
    # Entering far enough behind, but catching up before the end.
    assert find({"up": path("A", "B", 1000, 500), "up2": path("A", "B", 1200, 300)}, "closely")
    assert find({"up": path("A", "B", 1000, 100)}, "too fast")
    assert find({"up": path("A", "B", 900)}, "before its timetable")
    assert find({"up": path("B", "A", 1000)}, "stops in order")
    w.closures["s"] = [(1100, 1200)]
    assert find({"up": path("A", "B", 1150)}, "closed")
    assert not find({"up": path("A", "B", 1050)}, "closed")  # already on the segment, so it may finish
    w1, tr = two_stations(platforms=1)
    assert any("platform" in v for v in checker.violations(w1, tr, {"up": path("A", "B", 1000), "up2": path("A", "B", 1130)}))
    w1, tr = two_stations(one_way=True)
    assert any("does not lead" in v for v in checker.violations(w1, tr, {"down": path("B", "A", 1000)}))


@settings(max_examples=60, deadline=None)
@given(st.integers(0, 10**6))
def test_checker_notices_a_random_change_to_a_busy_plan(seed):
    e, rng = ENGINE, random.Random(seed)
    t = rng.choice([t for t in e.plan if len(e.plan[t].segs) > 1])
    p = e.plan[t]
    i = rng.randrange(1, len(p.visits))
    v = p.visits[i]
    # Arriving earlier breaks physics, whatever the other trains do.
    broken = p.shifted(i, arr=v.arr - rng.randint(1, 60), dep=v.dep if e.net.nodes[v.node].is_station else v.arr)
    assert checker.violations(e.world, e.trains, {**e.plan, t: broken})


ENGINE = engine(120, 2)


# ---- physics -------------------------------------------------------------------------------

@settings(max_examples=200)
@given(st.floats(1500, 20000), st.sampled_from([0.0, 16.0]), st.sampled_from([0.0, 16.0]), st.floats(16, 50), st.floats(0.2, 1.0))
def test_speed_profile_is_continuous_and_covers_the_distance(length, v0, v1, vmax, a):
    p = Profile(length, v0, v1, vmax, a)
    assert p.position(0) == 0 and abs(p.position(p.duration) - length) < 1e-6
    xs = [p.position(p.duration * k / 500) for k in range(501)]
    step = p.duration / 500
    assert all(-1e-6 <= b - a <= vmax * step + 1e-6 for a, b in zip(xs, xs[1:]))


# ---- planning ------------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(6))
def test_timetables_are_safe_by_both_independent_checks(seed):
    e = engine(100, seed)
    assert len(e.plan) == 100
    assert checker.violations(e.world, e.trains, e.plan) == []
    r = replay(e.world, e.trains, e.plan)
    assert r.problems == () and r.closest_metres > 500


def test_planner_is_optimal_for_one_train_on_an_empty_network():
    net = scenario.network(5, 3)
    w = World(net)
    p = Planner(w)
    for t in scenario.trains(net, 40, 3):
        if len(t.stops) == 2:
            got = p.search(t, Start(None, t.depart), Reservations(w))
            assert got.end - got.visits[0].dep == p.bound(t, t.stops[1])[t.stops[0]]


def test_planner_avoids_a_train_it_must_meet():
    w, tr = two_stations()
    res = Reservations(w)
    res.add("up", path("A", "B", 1000))
    down = Planner(w).search(tr["down"], Start(None, 1000), res)
    assert down.visits[0].dep == 1000 + 300 + 30  # as soon as the single track is clear
    assert checker.violations(w, tr, {"up": path("A", "B", 1000), "down": down}) == []


def test_waiting_plan_equals_the_original_when_nothing_happens():
    e = engine(80, 4)
    again = retime(e.world, e.trains, e.plan)
    assert checker.violations(e.world, e.trains, again) == []
    assert all(again[t].end <= e.plan[t].end for t in e.plan)


# ---- disruptions ---------------------------------------------------------------------------

def empty_platforms(e, n, at):
    return e.net.nodes[n].platforms - sum(v.node == n and v.arr <= at < v.dep + 60 for p in e.plan.values() for v in p.visits)


KINDS = ("close", "delay", "slow", "block", "all")


@pytest.mark.parametrize("seed,kind", [(s, k) for s in range(5) for k in KINDS])
def test_every_recovery_is_safe_and_never_worse_than_waiting(seed, kind):
    e, rng = engine(90, seed), random.Random(seed)
    at = rng.randrange(3000, 9000)
    use = utilisation(e.plan, e.net.segments)
    busiest = sorted(use, key=use.get)
    running = sorted(t for t, p in e.plan.items() if p.visits[0].arr < at < p.end)
    kw = {
        "close": {busiest[-1]: 2400, busiest[-3]: 1200},
        "delay": {t: rng.randrange(300, 1800) for t in rng.sample(running, min(3, len(running)))},
        "slow": {busiest[-2]: 10.0},
        "block": {n: (1, 3600) for n in ("N3", "N4", "S2") if empty_platforms(e, n, at) > 0},
    }
    before = dict(e.plan)
    e.disrupt(at, **(kw if kind == "all" else {kind: kw[kind]}))
    results = [e.propose(m) for m in ("wait", "reroute", "optimize")]
    for o in results:
        assert o.violations == [], o.method
        assert set(o.plan) | set(o.cancelled) == set(before)
        for t, p in o.plan.items():
            # The past can't change: everything that happened before the disruption is still there.
            for old, new in zip(before[t].visits, p.visits):
                if old.dep <= at:
                    assert (old.node, old.dep) == (new.node, new.dep)
    wait, reroute, best = (o.cost for o in results)
    assert best <= min(wait, reroute) and reroute <= wait
    e.commit("optimize")
    assert replay(e.world, e.trains, e.plan, start=at).problems == ()


def test_two_disruptions_in_a_row():
    e = engine(90, 7)
    e.disrupt(4000, close={"N2-N3": 1800})
    e.propose("reroute"), e.commit("reroute")
    e.disrupt(5000, close={"S2-S3": 1800}, delay={next(t for t, p in e.plan.items() if p.end > 6000): 600})
    e.propose("reroute"), e.commit("reroute")
    assert checker.violations(e.world, e.trains, e.plan, e.now) == []
    with pytest.raises(ValueError, match="backwards"):
        e.disrupt(4999)


def test_the_same_input_gives_the_same_plan():
    def go():
        e = engine(80, 5)
        e.disrupt(5000, close={"N3-N4": 2400})
        return [e.propose(m).plan for m in ("reroute", "optimize")]

    assert go() == go()


def test_coordinator_refuses_an_unsafe_proposal():
    e = engine(60, 1)
    e.disrupt(5000, close={"N2-N3": 1800})
    o = e.propose("reroute")
    t = next(t for t, p in o.plan.items() if p.visits[0].arr > 6000)
    o.plan[t] = o.plan[t].shifted(-1, arr=o.plan[t].end - 100)
    current = e.plan
    with pytest.raises(RuntimeError, match="unsafe"):
        e.commit("reroute")
    assert e.plan is current and e.log[-1]["event"] == "rejected"


def test_optimizer_finds_the_known_best_order():
    # A slow, unimportant train is planned first on a single track; letting the express go first is cheaper.
    w, tr = two_stations()
    tr["down"] = replace(tr["down"], priority=4)
    plan = {"up": path("A", "B", 1000, 192), "down": path("B", "A", 1222, 192)}
    run = w.run_time(tr["up"], "s", "A", "B")
    plan = {"up": path("A", "B", 1000, run), "down": path("B", "A", 1000 + run + 30, run)}
    starts = {t: Start(None, 1000) for t in plan}
    trains = {t: tr[t] for t in plan}
    due = {t: 1000 + run for t in plan}
    best = optimize(w, trains, starts, plan, due, now=0)
    assert best["down"].visits[0].dep == 1000 and best["up"].visits[0].dep == 1000 + run + 30
    assert checker.violations(w, trains, best) == []


# ---- deadlock detection --------------------------------------------------------------------

def test_wait_for_cycles():
    assert cycle({"a": {"b"}, "b": {"c"}}) is None  # c can move
    assert set(cycle({"a": {"b"}, "b": {"a"}, "c": {"a"}})) == {"a", "b"}
    assert cycle({"a": {"b", "x"}, "b": {"a"}}) is None  # x will leave


def test_trains_without_a_plan_deadlock():
    # One platform at each end of a single track, and a train at each end that wants the other platform.
    w, tr = two_stations(platforms=1)
    r = dispatch(w, {"up": tr["up"], "down": tr["down"]})
    assert set(r["deadlock"]["trains"]) == {"up", "down"}


# ---- input and API -------------------------------------------------------------------------

def test_scenario_files_round_trip_and_are_validated():
    net = scenario.network(5, 9)
    tr = scenario.trains(net, 20, 9)
    net2, tr2 = scenario.load(scenario.dump(net, tr))
    assert net2 == net and tr2 == tr
    with pytest.raises(ValueError, match="not a station"):
        scenario.load(scenario.dump(net, [replace(tr[0], stops=("N0", "J0"))]))


def test_api():
    from fastapi.testclient import TestClient

    from aegis.config import Settings
    from aegis.server import create_app

    with TestClient(create_app(Settings(persist=False, log_level="ERROR"))) as c:
        s = c.post("/api/scenario", json={"network": "synthetic", "trains": 40, "seed": 2}).json()
        assert len(s["plan"]) == 40 and "AEGIS" in c.get("/").text
        r = c.post("/api/disrupt", json={"at": 4000, "close": {s["busiest"]: 1800}})
        assert r.status_code == 200
        assert len(c.post("/api/propose").json()["proposals"]) == 3
        assert c.post("/api/commit/reroute").json()["log"][-1]["event"] == "commit"
        assert c.post("/api/disrupt", json={"at": 4000, "close": {"nowhere": 10}}).status_code == 409
        assert c.post("/api/disrupt", json={"at": 1}).status_code == 409
        assert c.post("/api/scenario", json={"trains": 10**6}).status_code == 422
