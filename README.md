# AEGIS

A digital twin of a railway network. It follows a clock, hears about incidents, works out recoveries in the background, checks every plan for safety, and explains why a train is late. It ships with a stylised model of India's main trunk corridors (about 400 trains, 36 stations) and a control-room screen.

> **Research software.** It is not certified, it is not connected to any real railway, and it must not be used to control real trains. The Indian network uses real station codes and approximate distances, but the timetable is generated.

```text
 incidents ──► mirror ──► predict ──► decide ──► verify ──► operator
 (feed/API)   (engine)   (stress     (wait,      (independent   accepts
                          tests,      reroute,    safety         or not
                          model)      optimize)   checker)
                              ▲                        │
                              └──── explain: why is this train late? ◄──┘
```

## Run it

You need Python 3.12 or later.

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows;  source .venv/bin/activate  on Linux and macOS
pip install -r requirements.txt
python -m aegis serve           # open http://127.0.0.1:8000
```

The first time you open it, a one-minute tour explains each part (press **? Tour** to repeat it). The coloured bar under the title always says, in plain words, what is happening and what to do next: press **Show me** and it closes a busy line, tries three fixes, and tells you which is best.

Other things to do: press **Play**, turn on **Live feed** to receive random incidents, or report one yourself under **Incidents**. Open **Recovery** to compare plans. Pick any train to see why it is late. The **Learn** tab explains what you are looking at.

Other commands:

```bash
python -m aegis demo            # close a busy segment in the terminal and compare recoveries
python -m aegis train           # train the model that predicts what a full replan achieves
python -m aegis export > s.json # print a scenario; load it again with  demo --scenario s.json
```

## What is in it

| Part | What it does | Where |
| --- | --- | --- |
| Network model | Stations, junctions, single and double track, speed profiles, safety margins | `model.py`, `india.py` |
| Planner | Earliest conflict-free path for one train around the others (safe-interval A\*), plus local search | `planner.py`, `reservations.py` |
| Fallback | Same routes, same order, only times move. Always exists, always safe | `retime.py` |
| Optimizer | OR-Tools CP-SAT reorders trains on fixed routes, window by window | `optimizer.py` |
| Safety gate | Independent checker, plus a physical replay that measures distances in metres | `checker.py`, `replay.py` |
| Twin runtime | Clock, incident feed, background advice on a fork, journal | `twin.py`, `feed.py`, `journal.py` |
| Explanation | Finds the tight constraint behind every wait and follows the blame to a root cause | `explain.py` |
| Analysis | Punctuality, passenger delay, line load, Monte-Carlo stress tests, closure ranking, where trains are held and why | `kpi.py`, `resilience.py`, `conflicts.py` |
| Learned model | Predicts what a full replan achieves, with an interval, in milliseconds | `forecast.py` |
| Server | REST and WebSocket API, API key, rate limit, audit log, metrics, health checks | `server.py`, `config.py` |
| Screen | Six screens: Command Centre, Network Twin (MapLibre map, PixiJS trains, React Flow graph), Train Operations, Conflict Intelligence, Scheduling Lab, Simulation Lab | `web/`, `ui/` |

## Configuration

Environment variables, all optional.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AEGIS_HOST`, `AEGIS_PORT` | `127.0.0.1`, `8000` | Where to listen. Use `0.0.0.0` only behind TLS and authentication |
| `AEGIS_API_KEY` | unset | When set, everything that changes the twin needs `X-API-Key` |
| `AEGIS_NETWORK`, `AEGIS_TRAINS`, `AEGIS_SEED` | `india`, `400`, `1` | The scenario to start with |
| `AEGIS_DATA_DIR` | `data` | Journal and audit log |
| `AEGIS_PERSIST` | `1` | Keep a journal so a restart rebuilds the same twin |
| `AEGIS_ON_TIME_SECONDS` | `600` | A train this late or less counts as on time |
| `AEGIS_RATE_LIMIT_PER_MIN` | `120` | Per client, for requests that change anything. `0` turns it off |
| `AEGIS_CORS_ORIGINS` | none | Comma-separated origins allowed to call the API from a browser |
| `AEGIS_LOG_LEVEL`, `AEGIS_LOG_JSON` | `INFO`, `1` | Logging |
| `AEGIS_MODEL_PATH` | `models/surrogate.joblib` | The trained model |

With Docker (the image is built from `Dockerfile`; see [docs/OPERATIONS.md](docs/OPERATIONS.md)):

```bash
AEGIS_API_KEY=choose-a-long-random-value docker compose up --build
```

## The API in one minute

```bash
curl localhost:8000/api/state                                   # everything the screen shows
curl -X POST localhost:8000/api/ingest -H 'content-type: application/json' \
  -d '{"events":[{"type":"close","segment":"KOTA-RTM","minutes":45,"note":"signal failure"}]}'
curl -X POST localhost:8000/api/advise                          # work out plans in the background
curl -X POST localhost:8000/api/commit/reroute                  # use one, after a second safety check
curl localhost:8000/api/train/EX012                             # schedule and "why is it late?"
curl localhost:8000/api/conflicts                               # where trains are held, and the safety check result
```

The interactive reference is at `/docs`. Health: `/healthz`, `/readyz`. Metrics: `/metrics`. Live updates: WebSocket `/ws`.

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest
ruff check .
```

About 80 tests. They cover every kind of unsafe plan, random damage to valid plans, speed profiles, deadlock detection, determinism, the Indian network, plans that must never rewrite the past, explanation, journal replay after a restart, the model, and the API (keys, limits, validation, WebSocket). Plans are checked two independent ways: by the times each resource is held, and by driving trains tick by tick and measuring the distance between them.

## Learn how it works

[docs/LEARN.md](docs/LEARN.md) is a guided course, from railway basics to the code, with exercises. [docs/DESIGN.md](docs/DESIGN.md) records the decisions and the limits. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers running it for real.

## License

MIT
