# Operations

## Run locally

```bash
python -m venv .venv && .venv/Scripts/activate
pip install -r requirements.txt
python -m aegis serve --host 127.0.0.1 --port 8000
```

Startup builds 400 trains on the Indian network, in about a second. More trains cost more: 1,500 trains takes about 7 s to build and a full reroute takes over a minute. The API refuses scenarios above `AEGIS_MAX_TRAINS`.

## Run with Docker

```bash
AEGIS_API_KEY=<long random value> docker compose up --build
```

The image runs as a non-root user, with a read-only root file system, no extra capabilities and a data volume at `/data`. The port is bound to localhost. **The image has not been built or tested in this repository's development session**, because no Docker daemon was running. CI builds it and checks `/readyz`.

## Run on Render

In Render choose **New > Blueprint** and pick this repository. `render.yaml` sets up the free plan: 150 trains, no journal, and no API key, so every visitor shares one simulation and may change it. The free plan sleeps after 15 minutes without visitors. The next visit wakes it, which takes a minute or two, and starts a fresh timetable.

GitHub Pages and Vercel don't fit, because the twin is one long-running process with its state in memory.

## Before exposing it

- Set `AEGIS_API_KEY`. Without it anyone who can reach the port can change the twin.
- Put it behind a TLS reverse proxy. The server itself speaks plain HTTP.
- Run **one** process. The twin is in memory, so two workers would be two different twins.
- Keep `AEGIS_CORS_ORIGINS` empty unless a browser app on another origin needs it.
- It is not safety-certified and must not be connected to real train control.

## Health and metrics

| Path | Use |
| --- | --- |
| `/healthz` | The process is up |
| `/readyz` | A scenario is loaded and the twin answers |
| `/metrics` | Prometheus: HTTP requests and latency, plus twin gauges (`aegis_trains`, `aegis_on_time_percent`, `aegis_average_delay_minutes`, `aegis_active_closures`, `aegis_job_running`, `aegis_live`, `aegis_clock_seconds`) |

Logs are JSON lines with a request ID (set `AEGIS_LOG_JSON=0` for plain text). Changes to the twin are also written to `data/audit.log` with the client, method, path and status.

## Data and backups

`data/journal.jsonl` is the twin's whole history. Copy it to back up; delete it to start fresh. A journal that cannot be replayed is renamed to `journal.jsonl.bad` and the twin starts from the configured scenario.

## The model

`models/surrogate.joblib` and its `.json` sidecar (with a SHA-256) are loaded at start. If the hash does not match, the file is refused and the AI estimate is switched off. Retrain with `python -m aegis train`.

## Upgrading

Replay is deterministic for a given version. After a change to the planner a journal may replay to a different plan. The journal stores operations, not plans, so this is safe, but the numbers can move.
