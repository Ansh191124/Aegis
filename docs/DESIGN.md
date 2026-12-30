# Design

## Model

Times are whole seconds. A train's path is a list of visits (arrive, depart) joined by segments. These margins are hard limits, and no cost can reduce them:

| Rule | Margin |
| --- | ---: |
| Same direction, at both ends of a segment | 120 s |
| Opposite directions on single track | first train clear, plus 30 s |
| Two trains through one junction | 60 s |
| Two trains at one platform | 60 s |

Trains follow a speed profile: accelerate, cruise, brake. They stop at every station and pass junctions at 16 m/s.

## How a disruption is handled

1. **Fallback.** Every route and the order at every resource stay the same, and only times move. The events form a graph without cycles, so this always has a solution. It is committed at once, so the active plan is always safe.
2. **Reroute.** Safe-interval path planning finds the earliest arrival for one train around all the others. Local search then takes out a few trains at a time, replans them, and keeps the result if the cost falls.
3. **Optimize.** CP-SAT may change the order and times of trains, but not their routes. It works on 24 trains at a time and keeps the others fixed.
4. **Commit.** The checker tests the chosen plan again. If it fails, the current plan stays.

A train that has left a station is committed until the next station. Its past is never changed.

The cost is delay × priority, plus 60 for each new route and 7,200 × priority for each cancelled train. Priorities are 4 for express, 2 for regional and 1 for freight.

## Decisions

**Reservations by time, instead of simulating and reacting.** Trains that simply take the next free track can end up blocking each other. `naive.py` shows this: it finds a deadlock in most busy scenarios, by looking for a cycle in the wait-for graph.

**The checker shares no logic with the planners.** If they shared code, one bug could hide in both. During development the checker caught a planner bug, where a cache confused the two directions of a single-track segment.

**Local search from a valid plan.** An earlier version replanned everything from scratch. On busy networks it often failed, because trains already at a platform blocked each other. Starting from the fallback means there is always a valid answer.

**Small windows for CP-SAT.** Given the whole timetable of 250 trains, the solver found no improvement in 10 seconds.

**Repeatable results.** The search ends after a number of rounds and CP-SAT uses its deterministic time limit, so the same input gives the same plan.

**In-memory data and no message queue.** The blueprint suggests PostgreSQL. One scenario on one machine doesn't need it.

## Limits

- Trains have no length, and each segment counts as one block with a time headway.
- Signals, gradients, crews and energy use aren't modelled.
- When a train is held between stations, AEGIS doesn't model exactly where it stops. The replay draws it as moving slowly, and leaves it out of the closest-distance figure.
- Disruptions take effect immediately. A planned closure for tomorrow can't be entered.
- A speed limit stays until the scenario is reset.
- Only empty platforms can be blocked.
- The "no plan" dispatcher is deliberately simple. Real dispatchers do much better.
- Networks are synthetic. You can load your own with `python -m aegis demo --scenario file.json`; `export` shows the format.

# Version 2: the twin

Version 1 solved one problem: given a disruption, find a safe plan. Version 2 wraps that in a loop that runs against a clock.

```text
feed / API ──► Twin ──► Engine (the committed plan, always safe)
                │
                ├─ advise: fork the engine, search in a background thread
                ├─ commit: independent check, refuse if it rewrites the past
                └─ journal: every change is written to disk before it counts
```

## Rules that hold everywhere

**The past is frozen.** A proposal records the clock when it was made (`frozen`). `commit` refuses a plan that changes any visit that had already departed by then, and the twin refuses to commit once the clock has moved past that time. Without this, advice computed for 12:00 could rewrite what happened at 12:05.

**Advice works on a fork.** `Engine.fork()` copies the state. The search runs on the copy. If the twin changed meanwhile (`twin.version` moved), the result is dropped as stale and a new search starts. The live plan is never touched by a search.

**Events are the source of truth.** The journal holds the scenario and each disrupt, lift and commit, in order. On restart, `restore` replays them and gets the same twin, because every step is deterministic. A torn last line from a crash is ignored. A journal that does not replay is renamed to `.bad` and the twin starts clean.

**The optimizer may not make things worse.** On the Indian network CP-SAT once returned a plan that cost 52,940 against 8,060 for the reroute, because a window's result was accepted without a comparison. `optimize` now keeps a window only if its cost is no higher, and a regression test pins this.

## Explanation

For every wait, `explain.py` finds the constraint that was tight (closure, headway, opposing train, junction, platform, hold) and which train held the resource. It then follows the blame from train to train until it reaches a cause that is not another train, such as a closure. The result is a chain, for example "EX012 waits for RJ004, which waits for a closed segment".

## The learned model

A full replan takes seconds to minutes on 400 trains. The model answers in milliseconds, so it can rank many what-if closures.

- Training data: random closures on the Indian network. Each one is replanned in full by the real planner (in a process pool). The answer is the delay the full replan removes.
- Target: the share of the waiting delay that a full replan recovers (0 to 1). The exact waiting delay is known from `retime` and is multiplied back in. Predicting the raw minutes instead failed: the target is heavy tailed, and the first model was worse than predicting the average (mean error 310 min against 86 for the baseline). It was deleted.
- Model: gradient boosting with quantile loss (10%, 50%, 90%), so each answer has an interval.
- It is loaded only if its checksum matches the sidecar file. The UI shows its measured error next to a naive baseline. If it does not beat the baseline, the card says so.
- It never decides anything. It ranks and previews. Plans still come from the planner and still pass the checker.

## The server

`create_app(settings)` is a factory, so tests make isolated apps. Changing routes need `X-API-Key` when `AEGIS_API_KEY` is set (constant-time compare) and are rate limited per client address. Every request has an ID that appears in the logs. Requests that change the twin go to an audit log. `/metrics` is Prometheus text, `/healthz` is liveness, `/readyz` is readiness. WebSocket connections from a foreign `Origin` are refused. The CSP allows only same-origin scripts, and the page escapes every server string it inserts.

## Limits of version 2

- The Indian network is stylised: real station codes, approximate coordinates and distances, generated timetable and train kinds. It says nothing about real Indian operations.
- The feed is simulated. `Feed` is a small protocol, so a real source can be added, but none exists here. There is no integration with any railway system.
- One twin per process. Running several workers would give several different twins.
- Trains pass junctions at a fixed speed, and the network has no signals, gradients, crews, rakes or energy.
- Blocking events and the clock are exact only up to the safety margins above. Real operations have more constraints.
- This is not safety-certified and must not control real trains.

## The screen

Six screens share one shell: **Command Centre** (the overview), **Network Twin** (the map, or the network as a graph), **Train Operations** (one train in detail), **Conflict Intelligence** (where trains are held up and why, plus the safety check result), **Scheduling Lab** (compare re-plans, apply one) and **Simulation Lab** (cause problems, stress tests, ranked what-ifs).

- **Map.** MapLibre draws tracks and stations from GeoJSON and takes their colour from *feature state* (closed, slow, load), which is updated only when it changes. PixiJS draws the trains on a transparent canvas on top and is rendered on demand, not on a timer. Train positions are interpolated in screen space, which is exact because MapLibre draws straight lines between the two ends. There are no map tiles: the network's coordinates are approximate, and nothing is fetched from another site. Without WebGL, or for a scenario with no coordinates, a plain canvas map (`map.js`) is used.
- **Graph.** React Flow shows stations as nodes and track as links, coloured by closure, slow-down and load. It is a view, not an editor of the railway: moving a node changes only the picture.
- **Conflict Intelligence.** `conflicts.py` reads the committed plan: the waits in the next hours grouped by cause and place, the pairs of trains running at exactly the minimum gap, and the independent checker's verdict. It reports no "predicted collisions" because the planner makes collisions impossible; what can be predicted is where trains are forced to wait.
- **Supply chain.** The three libraries are pinned, installed with install scripts off, bundled into `web/vendor/` and committed. CSP stays `default-src 'self'` with no `unsafe-eval`; the one addition is `blob:` for images. See `ui/README.md`.

## Measured model quality

Trained on 2,400 random closures of the 400-train Indian scenario, tested on 480 held out. Mean absolute error is 64.8 min, against 340.9 min for a constant-share baseline (the average recovery share times the exact waiting delay). The median error is 0 min: most closures recover nothing or everything, and the model gets those right. The 80% interval covered 91.5% of test cases. The mean delay in the data is 287.5 min, so an error of 65 min on a heavy-tailed target is useful for ranking but not precise. It was measured on this one generated scenario and one random seed. It says nothing about how it would do on a different network or on real data.
