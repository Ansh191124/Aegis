import argparse

from . import catalog, scenario
from .config import Settings
from .engine import Engine
from .naive import dispatch
from .replay import replay


def main():
    cfg = Settings.from_env()
    p = argparse.ArgumentParser(prog="aegis", description="Railway digital twin and rescheduling engine (research only)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the twin and its control-room screen")
    s.add_argument("--host", default=cfg.host)
    s.add_argument("--port", type=int, default=cfg.port)
    d = sub.add_parser("demo", help="close the busiest segment and compare recoveries")
    e = sub.add_parser("export", help="print a scenario as JSON")
    for q in (d, e):
        q.add_argument("--network", choices=sorted(catalog.NETWORKS), default="india")
        q.add_argument("--trains", type=int, default=200)
        q.add_argument("--columns", type=int, default=7, help="size of the synthetic grid")
        q.add_argument("--seed", type=int, default=1)
    d.add_argument("--scenario", help="a JSON file made by `export`")
    d.add_argument("--close-at", type=int, help="seconds on the twin clock (default: three hours after the start)")
    d.add_argument("--close-for", type=int, default=2700)
    t = sub.add_parser("train", help="train the surrogate model that predicts what a full replan achieves")
    t.add_argument("--samples", type=int, default=1200)
    t.add_argument("--workers", type=int, default=8)
    t.add_argument("--out", default=str(cfg.model_path))
    t.add_argument("--refit", action="store_true", help="fit again on the data saved by an earlier run, without simulating")
    a = p.parse_args()

    if a.cmd == "serve":
        import uvicorn

        uvicorn.run("aegis.server:create_app", factory=True, host=a.host, port=a.port, log_config=None, access_log=False)
        return
    if a.cmd == "train":
        train(a.samples, a.workers, a.out, a.refit)
        return
    built = catalog.build(a.network, a.trains, a.seed, a.columns)
    if a.cmd == "export":
        print(scenario.dump(built.net, built.services))
        return
    net, trains = built.net, built.services
    if a.scenario:
        with open(a.scenario) as f:
            net, trains = scenario.load(f.read())
    demo(net, trains, a.close_at if a.close_at is not None else built.start + 3 * 3600, a.close_for)


def train(samples, workers, out, refit=False):
    from pathlib import Path

    import numpy as np

    from . import forecast

    store = Path(out).with_name("surrogate_data.npz")
    if refit and store.exists():
        data = np.load(store)["data"]
        print(f"{len(data)} saved samples loaded; fitting...", flush=True)
    else:
        print(f"simulating about {samples} random closures on {workers} processes (each one runs a full replan)...", flush=True)
        data = forecast.collect(samples, workers)
        store.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(store, data=data)  # kept, so the model can be refitted without repeating the simulation
        print(f"{len(data)} samples collected and saved to {store}; fitting...", flush=True)
    sur = forecast.fit(data)
    forecast.save(sur, Path(out))
    for k, v in sur.metrics.items():
        if k != "features":
            print(f"  {k:<26}{v}")
    print(f"saved to {out}")


def demo(net, trains, at, duration):
    print("Research simulator. Not certified for, or connected to, any real railway.\n")
    engine = Engine(net, {t.id: t for t in trains})
    print(f"{len(engine.trains)} trains on {len(net.nodes)} nodes and {len(net.segments)} segments")
    r = replay(engine.world, engine.trains, engine.plan, tick=30)
    print(f"timetable replayed over {r.ticks} ticks: {len(r.problems)} problems, closest free-running trains {r.closest_metres:.0f} m apart")
    n = dispatch(engine.world, engine.trains)
    if n["deadlock"]:
        print(f"without a plan: deadlock at {clock(n['deadlock']['time'])} between {' -> '.join(n['deadlock']['trains'])}; {n['arrived']} of {n['total']} had arrived by then")
    else:
        print(f"without a plan: {n['arrived']} of {n['total']} arrived")
    use = {s: sum(1 for p in engine.plan.values() for sid, a in zip(p.segs, p.visits) if sid == s and at <= a.dep < at + 3 * 3600) for s in net.segments}
    seg = max(use, key=use.get)
    found = engine.disrupt(at, close={seg: duration})
    print(f"\n{clock(at)}  {seg}, the segment most trains enter soon, closes for {duration // 60} minutes: {len(found)} direct conflicts")
    for c in found[:3]:
        print("   ", c)
    print(f"\n{'method':<10}{'total delay':>13}{'worst':>9}{'late trains':>13}{'rerouted':>10}{'cancelled':>11}{'violations':>12}{'time':>9}")
    for m in ("wait", "reroute", "optimize"):
        o = engine.propose(m)
        print(f"{m:<10}{o.total_delay / 60:>9.0f} min{o.worst_delay / 60:>5.0f} min{o.late:>13}{o.rerouted:>10}{len(o.cancelled):>11}{len(o.violations):>12}{o.seconds:>7.1f} s")
    best = min(engine.proposals.values(), key=lambda o: o.cost)
    engine.commit(best.method)
    r = replay(engine.world, engine.trains, engine.plan, start=at, tick=30)
    print(f"\ncommitted '{best.method}' after a safety check; replay: {len(r.problems)} problems")


def clock(s):
    return f"day {s // 86400 + 1} {s % 86400 // 3600:02}:{s % 3600 // 60:02}"


if __name__ == "__main__":
    main()
