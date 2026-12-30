# Learn AEGIS

This is a course in how the project works, in the order it is easiest to understand. Each chapter says what to read and what to try. Start the app first (`python -m aegis serve`) and keep it open beside this page.

> **Fastest start.** Open the app, take the tour, then press the green **Show me** button and follow the bar at the top. The Learn tab in the app has a ten-minute walk-through. The chapters below explain how each part is built.

## 0. What a "digital twin" is, and what this one is not

A digital twin is a running model of a real system that is kept in step with it, so you can ask it questions before you act. For a railway the questions are: *what is late and why, what happens if this line closes, which fix is best, can I trust it?*

AEGIS has the shape of one:

```text
sense  ─►  mirror  ─►  predict  ─►  decide  ─►  verify  ─►  explain
(feed)    (engine)    (stress     (wait,       (checker)    (blame
                       test, ML)   reroute,                  chain)
                                   optimize)
```

What it is not: it is not connected to any real railway. The network and timetable are generated, and the feed is a random incident generator. Japan's and India's real systems rely on years of operational data, signalling integration and certification. AEGIS is a teaching and research system that shows the *ideas* honestly. Do not use it to control trains.

## 1. The railway model (`model.py`, `india.py`, `catalog.py`)

A network is **nodes** (stations, junctions) joined by **segments** (track). A segment is single or double track. A **train** has a kind (express, passenger, freight), a priority and a timetable of stops.

The rules that keep trains apart are *margins*, in seconds:

- same direction on one segment: 120 s headway
- opposite directions on single track: 30 s after the first is clear
- one junction: 60 s between trains
- one platform: 60 s between trains

`india.py` builds a stylised trunk network: 36 stations with real codes (NDLS, CSMT, HWH, MAS and so on), approximate positions and distances, and six train kinds with priorities and speeds. Everything else, including every train time, is generated from a seed, so the same seed gives the same railway every time.

*Try:* in the app, hover a station and a segment on the map. Then open `india.py` and find the station list.

## 2. Plans are reservations (`reservations.py`, `planner.py`)

Instead of moving trains and reacting, AEGIS **reserves** each resource for a time window. A plan is valid when no two reservations overlap by less than the margin. This avoids deadlock: two trains cannot each wait for the other's track, because the planner never lets both reservations exist.

To find a path for one train around all the others, `planner.py` uses **safe-interval path planning**: for each segment it lists the free time gaps, then runs A\* over (place, gap) pairs. It returns the earliest arrival.

*Try:* in `naive.py` a dispatcher without reservations is implemented. Run `python -m aegis demo` and compare it with the planned result.

## 3. The safe fallback (`retime.py`)

Keep every route and the order of trains at every resource, and move only times. This is a graph of "event A before event B by at least m seconds". The graph has no cycles, so a solution always exists, and finding it is fast (about 20 ms). It is the **always-safe answer**: when everything else fails, this plan is committed.

Because it is fast, it is also the engine of the stress tests in chapter 8.

## 4. Getting better plans (`engine.py`, `optimizer.py`)

`Engine` holds the committed plan and offers four ways to handle a disruption: wait (retime), reroute (planner plus local search), optimize (OR-Tools CP-SAT reorders trains in windows of 24), and the baseline. The cost is delay × priority, plus a penalty per reroute and a large one per cancellation, so an express matters more than a freight.

Two lessons from building it:
1. Local search that starts from a valid plan is much more reliable than replanning from scratch.
2. A solver can return a *worse* plan than you already have. `optimize` therefore keeps a result only if its cost is not higher. A test exists because this really happened.

*Try:* in the **Incidents** tab apply a preset, then open **Recovery** and read the table of options with their delay and cost.

## 5. The independent checker (`checker.py`, `replay.py`)

The checker is written separately from the planners and shares no logic with them. It tests the margins above on the final plan. `replay.py` is a second, different check: it drives every train second by second with real acceleration and braking and measures the distance between trains in metres.

A plan is committed only if the checker passes. When two programs written in different ways agree, a bug in one is unlikely to hide.

## 6. Time and events (`twin.py`, `journal.py`, `feed.py`)

`Twin` adds a clock and a loop. Key ideas:

- **Frozen past.** What has already happened cannot change. A proposal remembers the time it was made; committing it is refused if it would rewrite earlier visits or if the clock has moved on.
- **Fork and discard.** Advice is computed on a copy of the engine in a background thread. If the real twin changes meanwhile, the answer is stale and is thrown away.
- **Event sourcing.** Everything that changes the twin is appended to a journal (JSON lines, flushed to disk). After a restart the twin replays the journal and reaches the same state, because every step is deterministic.
- **Feed.** `feed.py` produces random incidents (closures, delays, blocks, fog, floods) with a seeded generator. Switch on **Live feed** to watch the twin react. A real feed would implement the same small interface.

*Try:* start the app, make an incident, stop the server, start it again. The incident is still there.

## 7. Explaining delays (`explain.py`)

For each wait, find which constraint was tight and who held the resource, then follow the chain until it reaches something that is not a train. Open **Trains**, pick a late train and read "why late": a chain like *EX012 ← RJ004 ← closure KOTA-RTM*.

This is what separates a tool operators can trust from a black box.

## 8. Measuring and stress testing (`kpi.py`, `resilience.py`)

- **KPIs:** on-time share (within `AEGIS_ON_TIME_SECONDS`), passenger delay, line load against a practical capacity of 12 trains per hour.
- **Stress test:** repeat random small delays many times with the fast fallback, and report how much a delay *amplifies* and which trains are fragile.
- **Criticality:** close each important segment in turn and rank by damage. This tells planners where redundancy matters.

*Try:* **AI** tab, run the stress test and the criticality scan.

## 9. The learned model (`forecast.py`)

A full replan is slow. A model trained on thousands of simulated closures can predict, in milliseconds, how much of the waiting delay a full replan would recover, and give an 80% interval. It uses gradient boosting with quantile loss.

Read the honesty rules in the design notes: the first model was worse than a naive average and was deleted; the target was redesigned; and the app shows the model's measured error beside the baseline. Machine learning is useful here only as a quick estimate. The planner and checker still make the real decision.

Train your own:

```bash
python -m aegis train --samples 2400 --workers 8
python -m aegis train --refit        # fit again from the saved data, without simulating
```

## 10. The server and the screen (`server.py`, `config.py`, `web/`, `ui/`)

The server is a FastAPI app made by `create_app(settings)`. It exposes the state, actions, analysis, health, metrics and a WebSocket that pushes ticks. Security is basic but real: optional API key, rate limit, audit log, strict headers, origin check on WebSocket.

The screen is plain JavaScript modules, no build step. `map.js` draws the canvas map with pan, zoom and load heat. `charts.js` draws the **Marey chart**, a time-distance diagram invented for railways: each train is a line, steep lines are slow, flat stretches are waiting. `learn.js` holds the in-app lessons.

The screen has six parts: Command Centre, Network Twin, Train Operations, Conflict Intelligence, Scheduling Lab and Simulation Lab. The map on Network Twin is MapLibre with PixiJS trains above it, and the Network graph view is React Flow; `ui/README.md` explains how those libraries are bundled. Conflict Intelligence is the page for chapter 7's explainer in bulk: it adds up every wait by cause and place (`conflicts.py`).

*Try:* open the Marey chart, find a flat stretch, click the train. Then open Conflict Intelligence and find the place where the most time is lost.

## 11. How the tests prove things (`tests/`)

- Every kind of unsafe plan must be rejected by the checker.
- Randomly damaged valid plans must be caught.
- The same input must give the same plan.
- Plans must not rewrite the past; stale advice must be dropped.
- A restart must restore the same twin; a bad journal must be set aside.
- The API must reject bad input, wrong keys and foreign WebSocket origins.

Run `python -m pytest`. Read one test in `tests/test_twin.py` before you change anything.

## 12. Exercises

1. Add a new train kind in `india.py` and see it in the app.
2. Change `HEADWAY` and see how many trains stay on time.
3. Add a new event type to `feed.py` and `Twin.apply_event`.
4. Write a feed that reads a CSV of delays.
5. Make the explainer name the station where the first wait happens.
6. Find the reroute that is costlier than waiting, and explain why.

## 13. What would be needed for real use

Real timetable and rake data, a live train-position feed, signalling and interlocking constraints, crew and rolling-stock rules, validation against real operations, a safety case and certification, high-availability deployment, and users who can override everything. None of that is in this repository. Treat AEGIS as a clear, tested core you could build on, not a product.
