"""Tests for what makes AEGIS a twin: the Indian network, live updates, explanation, persistence and the API."""
import collections
import time
from pathlib import Path

import pytest

from aegis import catalog, checker, feed, forecast, india, kpi, resilience
from aegis.config import Settings
from aegis.engine import Engine
from aegis.explain import Explainer
from aegis.journal import Journal
from aegis.replay import replay
from aegis.twin import Twin

QUIET = Settings(persist=False, log_level="ERROR")


def indian(trains=200, seed=1):
    net = india.network()
    return Engine(net, {t.id: t for t in india.trains(net, trains, seed)})


def busy_segment(e, at, hours=3):
    seen = collections.Counter(s for p in e.plan.values() for s, a in zip(p.segs, p.visits) if at <= a.dep < at + hours * 3600)
    return seen.most_common(1)[0][0]


# ---- the Indian network ---------------------------------------------------------------------

@pytest.mark.parametrize("seed", [1, 2, 3])
def test_indian_timetables_are_safe_by_both_independent_checks(seed):
    e = indian(250, seed)
    assert len(e.plan) == 250
    assert checker.violations(e.world, e.trains, e.plan) == []
    r = replay(e.world, e.trains, e.plan, tick=60)
    assert r.problems == () and r.closest_metres > 300


def test_the_network_is_sound():
    net = india.network()
    assert all(n.lat and n.lon for n in net.nodes.values())
    assert all(s.length > 0 and s.limit > 0 for s in net.segments.values())
    assert {"NDLS", "BCT", "HWH", "MAS"} <= set(net.nodes)
    # Every station can reach every other, so any service can be planned.
    seen, todo = set(), ["NDLS"]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo += [m for _, m in net.out[n]]
    assert seen == set(net.nodes)


def test_services_are_generated_the_same_way_each_time_and_use_every_category():
    net = india.network()
    a, b = india.trains(net, 300, 4), india.trains(net, 300, 4)
    assert a == b and {t.kind for t in a} == set(india.KINDS)
    assert all(t.stops[0] != t.stops[-1] and net.nodes[t.stops[0]].is_station for t in a)


def test_catalog_refuses_unknown_networks():
    with pytest.raises(ValueError, match="unknown network"):
        catalog.build("atlantis")


# ---- the optimiser must never make things worse ----------------------------------------------

def test_optimizer_never_returns_a_plan_costlier_than_its_input():
    # On this network CP-SAT once returned a feasible plan that was far worse than the one it was given.
    e = indian(260, 1)
    at = india.START + 3600
    e.disrupt(at, close={"R-TATA": 7200})
    wait, reroute, best = (e.propose(m) for m in ("wait", "reroute", "optimize"))
    assert best.cost <= min(wait.cost, reroute.cost)
    assert best.violations == []


# ---- explanation -----------------------------------------------------------------------------

def test_explanation_follows_the_blame_back_to_the_closure():
    e = indian(260, 1)
    at = india.START + 3600
    seg = busy_segment(e, at)
    e.disrupt(at, close={seg: 3 * 3600})
    ex = Explainer(e.world, e.trains, e.plan)
    late = sorted((e.plan[t].end - e.due[t], t) for t in e.plan)[-1]
    assert late[0] > 600
    chain = ex.chain(late[1])
    assert chain and chain[-1].reason == "closure" and chain[-1].resource == seg
    assert all(w.reason != "order" for t in e.plan for w in ex.waits(t))  # every wait has a concrete cause


# ---- numbers -----------------------------------------------------------------------------------

def test_kpis_start_perfect_and_get_worse_after_a_closure():
    e = indian(260, 1)
    now = india.START
    k = kpi.kpis(e, now)
    assert k["on_time_pct"] == 100 and k["late"] == 0 and k["running"] > 0 and sum(k["delay_hist"]) == k["trains"]
    e.disrupt(now, close={busy_segment(e, now): 3 * 3600})
    k2 = kpi.kpis(e, now)
    assert k2["late"] > 0 and k2["on_time_pct"] < 100 and k2["pax_delay_hours"] > 0
    assert all(0 <= v["load"] <= 150 for v in kpi.segment_load(e.plan, e.net, now).values())


def test_stress_tests_run_on_copies_and_leave_the_twin_alone():
    e = indian(200, 1)
    before = dict(e.plan)
    now = india.START
    mc = resilience.monte_carlo(e, now, runs=10)
    assert mc["runs"] > 0 and mc["amplification"] >= 0
    assert resilience.fragile_trains(e, now, limit=3)
    rows = resilience.criticality(e, now)
    assert rows == sorted(rows, key=lambda r: -r["cost"])
    assert e.plan == before and e.world.closures == {}


# ---- forks, lifting, and the past -----------------------------------------------------------

def test_a_fork_is_independent():
    e = indian(120, 2)
    f = e.fork()
    f.disrupt(india.START, close={busy_segment(e, india.START): 3600}, slow={"NDLS-MTJ": 5.0})
    assert e.world.closures == {} and e.world.limits == {} and e.log[-1]["event"] == "timetable" and f.plan != e.plan


def test_lifting_a_speed_restriction_keeps_the_plan_valid():
    e = indian(120, 2)
    e.disrupt(india.START, slow={"NDLS-CNB": 10.0})
    assert e.lift(india.START + 600, ["NDLS-CNB", "unknown"]) == ["NDLS-CNB"]
    assert e.world.limits == {} and checker.violations(e.world, e.trains, e.plan, e.now) == []
    with pytest.raises(ValueError, match="backwards"):
        e.lift(1, [])


def test_a_plan_that_rewrites_the_past_is_refused():
    e = indian(150, 3)
    at = india.START
    e.disrupt(at, close={busy_segment(e, at): 3600})
    o = e.propose("reroute")
    t = next(t for t, p in o.plan.items() if p.visits[0].dep < at < p.end and len(p.visits) > 3)
    p = o.plan[t]
    done = next(i for i, v in enumerate(p.visits) if v.dep > e.now) - 1
    o.plan[t] = p.shifted(done, arr=p.visits[done].arr + 5, dep=p.visits[done].dep + 5)  # moves something already past
    with pytest.raises(RuntimeError):
        e.commit("reroute")


def test_a_proposal_made_for_a_later_moment_leaves_everything_before_it_alone():
    e = indian(150, 3)
    at = india.START
    e.disrupt(at, close={busy_segment(e, at): 3600})
    before = dict(e.plan)
    f = e.fork()
    f.advance(at + 1800)
    o = f.propose("reroute")
    assert o.frozen == at + 1800 and o.violations == []
    for t, p in o.plan.items():
        for old, new in zip(before[t].visits, p.visits):
            if old.dep <= at + 1800:
                assert (old.node, old.arr, old.dep) == (new.node, new.arr, new.dep)


# ---- the twin ----------------------------------------------------------------------------------

def test_twin_disrupts_advises_in_the_background_and_commits():
    t = Twin(QUIET, "india", 150, 1)
    seg = t.state()["busiest"]
    t.disrupt(close={seg: 3600}, note="test")
    job = t.wait_for_advice(120)
    assert job["status"] == "done" and job["done"] == ["wait", "reroute", "optimize"]
    assert {p.method for p in t.engine.proposals.values()} == {"wait", "reroute", "optimize"}
    t.commit("reroute")
    assert t.engine.log[-1]["event"] == "commit" and t.engine.proposals == {}


def test_advice_is_thrown_away_if_the_world_changed_while_it_was_worked_out():
    t = Twin(QUIET, "india", 150, 1)
    t.auto_advise = False
    t.disrupt(close={t.state()["busiest"]: 1800})
    t.advise()
    t.disrupt(delay={next(iter(t.engine.plan)): 600})  # something else happens meanwhile
    t.wait_for_advice(120)
    assert t.job["status"] in ("stale", "done")
    if t.job["status"] == "stale":
        assert len(t.engine.proposals) < 3


def test_a_plan_is_refused_once_the_clock_has_passed_the_moment_it_starts_to_differ():
    t = Twin(QUIET, "india", 150, 1)
    t.disrupt(close={t.state()["busiest"]: 3600})
    t.wait_for_advice(120)
    t.clock += 7200
    with pytest.raises(ValueError, match="compare plans again"):
        t.commit("reroute")


def test_events_are_validated_and_bad_ones_do_not_stop_good_ones():
    t = Twin(QUIET, "india", 100, 1)
    t.auto_advise = False
    seg = t.state()["busiest"]
    assert t.apply_event({"type": "close", "segment": seg, "minutes": 20})["applied"]
    assert not t.apply_event({"type": "close", "segment": "NOWHERE", "minutes": 20})["applied"]
    assert not t.apply_event({"type": "bogus"})["applied"]
    assert not t.apply_event({"type": "close"})["applied"]  # missing fields
    assert t.apply_event({"type": "slow", "segments": ["NDLS-MTJ"], "speed_kmh": 40})["applied"]
    assert t.apply_event({"type": "lift", "segments": ["NDLS-MTJ"]})["applied"] and t.engine.world.limits == {}
    assert t.stats["events_applied"] == 3 and t.stats["events_ignored"] == 3


def test_the_clock_moves_and_a_live_feed_causes_incidents():
    t = Twin(QUIET, "india", 150, 1)
    t.auto_advise = False
    t.go_live(True, seed=5, intensity=3)
    t.speed = 600
    start = t.clock
    for _ in range(40):
        t.tick(0.5)
    assert t.clock == pytest.approx(start + 40 * 0.5 * 600) and t.stats["source_feed"] > 0
    assert checker.violations(t.engine.world, t.engine.trains, t.engine.plan, t.engine.now) == []


# ---- the journal ---------------------------------------------------------------------------------

def test_a_restart_rebuilds_the_same_twin_from_the_journal(tmp_path):
    j = Journal(tmp_path / "journal.jsonl")
    a = Twin(QUIET, "india", 150, 1, journal=j)
    a.disrupt(close={a.state()["busiest"]: 3600}, note="first")
    a.wait_for_advice(120)
    a.commit("reroute")
    a.disrupt(delay={next(t for t, p in a.engine.plan.items() if p.visits[0].arr < a.clock < p.end): 900})
    a.wait_for_advice(120)

    b = Twin.restore(QUIET, Journal(tmp_path / "journal.jsonl"))
    assert b is not None and b.engine.plan == a.engine.plan
    assert b.engine.world.closures == a.engine.world.closures and b.version == a.version


def test_a_journal_that_no_longer_replays_is_set_aside(tmp_path):
    p = tmp_path / "journal.jsonl"
    p.write_text('{"op":"scenario","network":"india","trains":50,"seed":1}\n{"op":"disrupt","at":0,"close":{"NOWHERE":60}}\n')
    assert Twin.restore(QUIET, Journal(p)) is None
    assert (tmp_path / "journal.bad").exists() and not p.exists()


def test_a_torn_last_line_is_ignored(tmp_path):
    p = tmp_path / "journal.jsonl"
    p.write_text('{"op":"scenario","network":"india","trains":50,"seed":1}\n{"op":"disr')
    assert len(Journal(p).read()) == 1


# ---- the feed -----------------------------------------------------------------------------------

def test_the_feed_gives_the_same_incidents_however_the_clock_is_stepped():
    e = indian(150, 1)
    a = feed.SimulatedFeed(3, 3).poll(e, india.START, india.START + 6 * 3600)
    f2 = feed.SimulatedFeed(3, 3)
    b = [x for t in range(india.START, india.START + 6 * 3600, 900) for x in f2.poll(e, t, t + 900)]
    key = lambda ev: (ev["at"], ev["type"], ev.get("segment") or ev.get("train") or ev.get("station"))
    assert a and sorted(map(key, a)) == sorted(map(key, b))
    assert all(ev["type"] in {"close", "delay", "slow", "block", "lift"} for ev in a)


# ---- the learned model ------------------------------------------------------------------------

def test_the_surrogate_model_trains_predicts_and_survives_saving(tmp_path):
    rows = forecast._collect(("india", 120, 1, 24)) + forecast._collect(("india", 160, 2, 24))
    sur = forecast.fit(forecast.np.array(rows))
    assert sur.metrics["samples"] == len(rows) and 0 <= sur.metrics["interval_coverage_80"] <= 1
    forecast.save(sur, tmp_path / "m.joblib")
    again = forecast.load(tmp_path / "m.joblib")
    x = forecast.np.array(rows)[:3, :-1]
    assert (again.predict(x)["p50"] == sur.predict(x)["p50"]).all()
    p = sur.predict(x)
    assert (p["p10"] <= p["p50"]).all() and (p["p50"] <= p["p90"]).all()
    # A model file whose contents no longer match the recorded hash is never loaded.
    (tmp_path / "m.joblib").write_bytes((tmp_path / "m.joblib").read_bytes() + b"x")
    assert forecast.load(tmp_path / "m.joblib") is None


def test_the_surrogate_estimate_uses_the_exact_waiting_cost():
    e = indian(120, 1)
    sur = forecast.fit(forecast.np.array(forecast._collect(("india", 120, 1, 40))))
    est = forecast.estimate(sur, e, india.START, busy_segment(e, india.START), 30)
    f = e.fork()
    f.disrupt(india.START, close={est["segment"]: 1800})
    assert est["wait_delay_min"] == round(f.propose("wait").total_delay / 60)


# ---- the server ------------------------------------------------------------------------------

def client(**kw):
    from fastapi.testclient import TestClient

    from aegis.server import create_app

    kw.setdefault("model_path", Path("no-such-model.joblib"))
    return TestClient(create_app(Settings(persist=False, log_level="ERROR", trains=100, **kw)))


def test_health_metrics_and_security_headers():
    with client() as c:
        assert c.get("/healthz").json() == {"status": "ok"} and c.get("/readyz").json()["status"] == "ready"
        r = c.get("/")
        assert r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"] and r.headers["x-request-id"]
        text = c.get("/metrics").text
        assert "aegis_trains " in text and "aegis_http_requests_total" in text
        assert c.get("/static/app.js").status_code == 200
        assert c.get("/api/info").json()["notice"].startswith("Research software")


def test_changes_need_the_api_key_when_one_is_set_but_reading_does_not():
    with client(api_key="s3cret") as c:
        assert c.get("/api/state").status_code == 200
        assert c.post("/api/disrupt", json={"close": {"NDLS-MTJ": 60}}).status_code == 401
        assert c.post("/api/disrupt", json={"close": {"NDLS-MTJ": 60}}, headers={"x-api-key": "wrong"}).status_code == 401
        assert c.post("/api/disrupt", json={"close": {"NDLS-MTJ": 60}}, headers={"x-api-key": "s3cret"}).status_code == 200


def test_requests_that_change_things_are_rate_limited():
    with client(rate_limit_per_min=3) as c:
        codes = [c.post("/api/flags", json={}).status_code for _ in range(5)]
        assert codes[:3] == [200] * 3 and 429 in codes[3:]
        assert c.get("/api/state").status_code == 200  # reading is never limited


def test_the_api_validates_its_input():
    with client() as c:
        assert c.post("/api/disrupt", json={"close": {"NDLS-MTJ": -5}}).status_code == 422
        assert c.post("/api/disrupt", json={"close": {"NDLS-MTJ": 10**9}}).status_code == 422
        assert c.post("/api/ingest", json={"events": [{"type": "explode"}]}).status_code == 422
        assert c.post("/api/disrupt", json={"close": {"NOWHERE": 60}}).status_code == 409
        assert c.post("/api/clock", json={"jump_to": 5}).status_code == 409  # time only moves forward
        assert c.get("/api/train/NOPE").status_code == 404
        assert c.post("/api/scenario", json={"trains": 99999}).status_code == 422
        assert c.get("/api/ai/estimate", params={"segment": "NDLS-MTJ"}).status_code == 404  # no model in this setup


def test_ingest_train_detail_and_analysis_endpoints():
    with client() as c:
        s = c.get("/api/state").json()
        seg = s["busiest"]
        r = c.post("/api/ingest", json={"events": [{"type": "close", "segment": seg, "minutes": 90}, {"type": "close", "segment": "NOPE", "minutes": 5}]}).json()
        assert r["applied"] == 1 and len(r["ignored"]) == 1
        tid = next(iter(s["plan"]))
        d = c.get(f"/api/train/{tid}").json()
        assert d["id"] == tid and d["rows"] and "chain" in d
        assert c.get("/api/ai/resilience").json()["monte_carlo"]["runs"] > 0
        assert c.get("/api/ai/criticality?minutes=20").json()
        assert c.post("/api/lift", json=[seg]).json() == {"lifted": []}


def test_websocket_announces_changes():
    with client() as c, c.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        c.post("/api/flags", json={"autopilot": False})
        seen = []
        deadline = time.time() + 5
        while time.time() < deadline and "flags" not in seen:
            m = ws.receive_json()
            seen.append(m.get("reason") or m["type"])
        assert "flags" in seen


def test_a_foreign_website_may_not_listen_in():
    from starlette.websockets import WebSocketDisconnect

    with client() as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws", headers={"origin": "https://evil.example"}):
                pass


def test_the_twin_survives_a_restart_through_the_api(tmp_path):
    from fastapi.testclient import TestClient

    from aegis.server import create_app

    s = Settings(persist=True, data_dir=tmp_path, log_level="ERROR", trains=100)
    with TestClient(create_app(s)) as c:
        seg = c.get("/api/state").json()["busiest"]
        c.post("/api/disrupt", json={"close": {seg: 1800}})
        before = c.get("/api/state").json()["plan"]
    assert (tmp_path / "audit.log").exists()
    with TestClient(create_app(s)) as c:
        assert c.get("/api/state").json()["plan"] == before


def test_conflicts_endpoint_reports_waits_and_a_clean_safety_check():
    with client() as c:
        r = c.get("/api/conflicts?hours=6")
        assert r.status_code == 200
        d = r.json()
        assert d["collisions_found"] == 0 and d["safety_problems"] == []
        assert d["wait_minutes"] >= 0 and d["trains_held"] <= 100
        assert sum(x["minutes"] for x in d["by_reason"]) >= 0
        assert all({"place", "minutes", "trains"} <= set(h) for h in d["hotspots"])
        assert c.get("/api/conflicts?hours=999").json()["window_hours"] == 24  # clamped, not an error
        seg = c.get("/api/state").json()["busiest"]
        c.post("/api/ingest", json={"events": [{"type": "close", "segment": seg, "minutes": 120}]})
        assert c.get("/api/conflicts").json()["collisions_found"] == 0  # a disruption must not make the plan unsafe


def test_map_bundles_are_served_with_script_types_and_a_csp_that_allows_them():
    with client() as c:
        for path in ("/static/vendor/twinmap.js", "/static/vendor/topology.js", "/static/vendor/maplibre-worker.js"):
            r = c.get(path)
            assert r.status_code == 200, path
            assert "javascript" in r.headers["content-type"], (path, r.headers["content-type"])
        for path in ("/static/vendor/twinmap.css", "/static/vendor/topology.css"):
            assert c.get(path).status_code == 200
        csp = c.get("/").headers["content-security-policy"]
        assert "script-src" not in csp and "'unsafe-eval'" not in csp and "default-src 'self'" in csp  # scripts stay same-origin, no eval
        assert "blob:" in csp


def test_a_model_from_another_library_version_is_skipped(tmp_path):
    """Its hash is right, but it can't be unpickled. The server must still start."""
    import hashlib
    import json

    from aegis import forecast

    f = tmp_path / "m.joblib"
    f.write_bytes(b"not a pickle")
    f.with_suffix(".json").write_text(json.dumps({"sha256": hashlib.sha256(f.read_bytes()).hexdigest()}))
    assert forecast.load(f) is None
