"""Closes the busiest segment for 45 minutes in many scenarios. Prints the tables in docs/BENCHMARKS.md.

    python benchmarks/run.py
"""
import pathlib
import statistics as st
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from aegis import scenario
from aegis.engine import Engine, utilisation
from aegis.naive import dispatch
from aegis.replay import replay

print("| Trains | Stations | Timetable | Wait, delay | Reroute, delay | Optimize, delay | Reroute time | Optimize time | Unsafe plans |")
print("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
stuck = runs = 0
for trains, columns in ((50, 7), (100, 7), (200, 7), (300, 9)):
    rows, bad = [], 0
    for seed in range(1, 6):
        net = scenario.network(columns, seed)
        t = time.perf_counter()
        e = Engine(net, {x.id: x for x in scenario.trains(net, trains, seed)})
        row = [time.perf_counter() - t]
        runs += 1
        stuck += dispatch(e.world, e.trains)["deadlock"] is not None
        use = utilisation(e.plan, net.segments)
        e.disrupt(7200, close={max(use, key=use.get): 2700})
        out = [e.propose(m) for m in ("wait", "reroute", "optimize")]
        bad += sum(bool(o.violations) for o in out)
        e.commit("optimize")
        bad += bool(replay(e.world, e.trains, e.plan, start=7200).problems)
        rows.append(row + [o.total_delay / 60 for o in out] + [o.seconds for o in out[1:]])
    m = [st.median(c) for c in zip(*rows)]
    print(f"| {trains} | {2 * columns} | {m[0]:.2f} s | {m[1]:,.0f} min | {m[2]:,.0f} min | {m[3]:,.0f} min | {m[4]:.1f} s | {m[5]:.1f} s | {bad} |", flush=True)
print(f"\nWithout a plan, trains deadlocked in {stuck} of {runs} scenarios.")
