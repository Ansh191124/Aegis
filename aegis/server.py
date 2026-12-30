"""HTTP and WebSocket API for the twin, and the control-room screen.

One twin per process: a twin is a single live model of one network, and it holds state in memory. To serve
several networks, run one process for each. Anything that changes the twin needs the API key, if one is set.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import logging.handlers
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path as File
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from pydantic import BaseModel, Field

from . import __version__, catalog, forecast, kpi
from .config import Settings
from .journal import Journal
from .twin import Twin

WEB = File(__file__).parent / "web"
request_id: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
log = logging.getLogger("aegis.server")
audit_log = logging.getLogger("aegis.audit")


# ---- logging --------------------------------------------------------------------------------

class JsonFormatter(logging.Formatter):
    def format(self, r: logging.LogRecord) -> str:
        d = {"ts": self.formatTime(r, "%Y-%m-%dT%H:%M:%S"), "level": r.levelname, "logger": r.name, "msg": r.getMessage(), "request_id": request_id.get()}
        d.update(getattr(r, "extra_fields", {}))
        if r.exc_info:
            d["exc"] = self.formatException(r.exc_info)
        return json.dumps(d, default=str)


def configure_logging(s: Settings) -> None:
    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter() if s.log_json else logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root.addHandler(h)
    root.setLevel(s.log_level)
    audit_log.propagate = False
    for old in list(audit_log.handlers):
        audit_log.removeHandler(old)
        old.close()
    audit_log.setLevel(logging.INFO)
    if s.persist:
        s.data_dir.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(s.data_dir / "audit.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(JsonFormatter())
        audit_log.addHandler(fh)
    else:
        audit_log.addHandler(logging.NullHandler())


# ---- request bodies -------------------------------------------------------------------------

Seconds = Annotated[int, Field(gt=0, le=7 * 86400)]


class ScenarioReq(BaseModel):
    network: Literal["india", "synthetic"] = "india"
    trains: int = Field(400, ge=1)
    columns: int = Field(7, ge=3, le=12)
    seed: int = Field(1, ge=0, le=10**6)


class DisruptReq(BaseModel):
    at: int | None = Field(None, ge=0)
    close: dict[str, Seconds] | None = None
    delay: dict[str, Seconds] | None = None
    slow: dict[str, Annotated[float, Field(gt=0, le=60)]] | None = None
    block: dict[str, tuple[int, Seconds]] | None = None
    note: str | None = Field(None, max_length=120)


class EventReq(BaseModel):
    type: Literal["close", "delay", "slow", "block", "lift"]
    at: int | None = Field(None, ge=0)
    segment: str | None = Field(None, max_length=40)
    segments: list[str] | None = Field(None, max_length=200)
    train: str | None = Field(None, max_length=40)
    station: str | None = Field(None, max_length=40)
    minutes: float | None = Field(None, gt=0, le=7 * 1440)
    platforms: int = Field(1, ge=1, le=20)
    speed_kmh: float | None = Field(None, gt=0, le=200)
    note: str | None = Field(None, max_length=120)


class IngestReq(BaseModel):
    events: list[EventReq] = Field(max_length=200)


class ClockReq(BaseModel):
    playing: bool | None = None
    speed: float | None = Field(None, gt=0, le=3600)
    jump_to: int | None = Field(None, ge=0)


class LiveReq(BaseModel):
    enabled: bool
    seed: int | None = Field(None, ge=0, le=10**6)
    intensity: float | None = Field(None, gt=0, le=5)


class FlagsReq(BaseModel):
    auto_advise: bool | None = None
    autopilot: bool | None = None


# ---- websocket hub --------------------------------------------------------------------------

class Hub:
    """Fans messages out to every connected screen. Slow clients lose their oldest messages, not the twin."""

    def __init__(self):
        self.clients: set[asyncio.Queue] = set()

    def publish(self, msg: dict) -> None:
        for q in list(self.clients):
            if q.full():
                q.get_nowait()
            q.put_nowait(msg)


# ---- metrics --------------------------------------------------------------------------------

class TwinCollector:
    """Reads the twin's numbers when Prometheus asks, so there are no counters to keep in step."""

    def __init__(self, app: FastAPI):
        self.app = app

    def collect(self):
        twin: Twin | None = getattr(self.app.state, "twin", None)
        if twin is None:
            return
        with twin.lock:
            k = kpi.kpis(twin.engine, int(twin.clock), twin.settings.on_time_seconds)
            for name, doc, value in [
                ("aegis_clock_seconds", "Twin clock, seconds from the start of the timetable", twin.clock),
                ("aegis_trains", "Trains in the committed plan", k["trains"]),
                ("aegis_trains_running", "Trains on the network now", k["running"]),
                ("aegis_on_time_percent", "Share of trains forecast on time", k["on_time_pct"]),
                ("aegis_average_delay_minutes", "Average forecast delay", k["avg_delay_min"]),
                ("aegis_active_closures", "Segments with a closure window", sum(bool(v) for v in twin.engine.world.closures.values())),
                ("aegis_job_running", "1 while advice is being worked out", float(twin.job["status"] == "running")),
                ("aegis_live", "1 while the incident feed is on", float(twin.live)),
            ]:
                g = GaugeMetricFamily(name, doc)
                g.add_metric([], float(value))
                yield g
            for key, doc in [("disruptions", "Disruptions applied"), ("commits", "Plans committed"), ("advice_runs", "Advice jobs finished"),
                             ("events_applied", "Feed events applied"), ("events_ignored", "Feed events ignored as invalid"), ("solve_seconds", "Seconds spent solving")]:
                g = GaugeMetricFamily(f"aegis_{key}_total", doc)
                g.add_metric([], float(twin.stats.get(key, 0)))
                yield g


# ---- the app --------------------------------------------------------------------------------

def create_app(settings: Settings | None = None) -> FastAPI:
    s = settings or Settings.from_env()
    configure_logging(s)
    registry = CollectorRegistry()
    requests = Counter("aegis_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=registry)
    latency = Histogram("aegis_http_request_seconds", "HTTP request time", ["route"], registry=registry, buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30))
    hits: dict[str, deque] = defaultdict(deque)
    hub = Hub()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        loop = asyncio.get_running_loop()
        journal = Journal(s.data_dir / "journal.jsonl") if s.persist else None
        twin = None
        if journal:
            twin = await asyncio.to_thread(Twin.restore, s, journal)
            if twin:
                log.info("twin restored from the journal", extra={"extra_fields": {"records": twin.stats["restored_records"]}})
        if twin is None:
            twin = await asyncio.to_thread(Twin, s, s.network, s.trains, s.seed, 7, journal)
        twin.listeners.append(lambda m: loop.call_soon_threadsafe(hub.publish, m))
        app.state.twin, app.state.model = twin, forecast.load(s.model_path)
        log.info("ready", extra={"extra_fields": {"network": twin.params, "model": app.state.model is not None}})

        async def ticker():
            last = time.monotonic()
            while True:
                await asyncio.sleep(0.25)
                now = time.monotonic()
                dt, last = now - last, now
                t = app.state.twin
                if t.playing:
                    try:
                        await asyncio.to_thread(t.tick, dt)
                    except Exception:
                        log.exception("tick failed")
                    hub.publish({"type": "tick", "clock": int(t.clock), "playing": t.playing, "speed": t.speed, "rev": t.rev})

        task = asyncio.create_task(ticker())
        yield
        task.cancel()

    app = FastAPI(title="AEGIS", version=__version__, lifespan=lifespan)
    app.state.settings = s
    registry.register(TwinCollector(app))
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.middleware("http")
    async def wrap(request: Request, call_next):
        rid = request.headers.get("x-request-id", "")
        rid = rid if re.fullmatch(r"[A-Za-z0-9-]{1,64}", rid) else uuid.uuid4().hex[:12]
        token = request_id.set(rid)
        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            log.exception("unhandled error")
            response = JSONResponse({"detail": "internal error"}, status_code=500)
        finally:
            route = request.scope.get("route")
            name = getattr(route, "path", "unmatched")
            requests.labels(request.method, name, str(status)).inc()
            latency.labels(name).observe(time.perf_counter() - t0)
            if request.method not in ("GET", "HEAD", "OPTIONS"):
                audit_log.info("request", extra={"extra_fields": {"client": client(request), "method": request.method, "path": request.url.path, "status": status}})
            request_id.reset(token)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'"
        return response

    if s.cors_origins:
        from fastapi.middleware.cors import CORSMiddleware

        app.add_middleware(CORSMiddleware, allow_origins=list(s.cors_origins), allow_methods=["GET", "POST"], allow_headers=["X-API-Key", "Content-Type"])

    def client(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def guard(request: Request) -> None:
        """For everything that changes the twin: the API key, if one is set, and a per-client rate limit."""
        if s.api_key and not secrets.compare_digest(request.headers.get("x-api-key", ""), s.api_key):
            raise HTTPException(401, "this twin needs an API key (X-API-Key)")
        if s.rate_limit_per_min:
            q, now = hits[client(request)], time.monotonic()
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= s.rate_limit_per_min:
                raise HTTPException(429, "too many requests; slow down")
            q.append(now)

    Guard = Depends(guard)

    def twin() -> Twin:
        return app.state.twin

    def run(f):
        try:
            return f()
        except KeyError as err:
            raise HTTPException(404, f"not found: {err.args[0]}") from err
        except (ValueError, RuntimeError) as err:
            raise HTTPException(409, str(err)) from err

    # ---- health and metrics ----

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz():
        if getattr(app.state, "twin", None) is None:
            raise HTTPException(503, "twin is still being built")
        return {"status": "ready", "version": __version__}

    @app.get("/metrics")
    def metrics():
        return PlainTextResponse(generate_latest(registry), media_type="text/plain; version=0.0.4")

    @app.get("/api/info")
    def info():
        return {"version": __version__, "auth_required": bool(s.api_key), "networks": catalog.NETWORKS, "max_trains": s.max_trains,
                "model": app.state.model.metrics if app.state.model else None,
                "notice": "Research software. Not certified. Must not be used to control real trains."}

    # ---- reading ----

    @app.get("/api/state")
    def state():
        return twin().state()

    @app.get("/api/train/{tid}")
    def train(tid: str):
        return run(lambda: twin().train(tid))

    @app.get("/api/conflicts")
    def conflicts(hours: int = 6):
        return twin().conflicts(max(1, min(hours, 24)) * 3600)

    @app.get("/api/ai/resilience")
    def resilience():
        return twin().resilience()

    @app.get("/api/ai/criticality")
    def criticality(minutes: int = 30):
        return twin().criticality(max(5, min(minutes, 240)))[:25]

    def need_model():
        if app.state.model is None:
            raise HTTPException(404, "no trained model; run `python -m aegis train`")
        return app.state.model

    @app.get("/api/ai/estimate")
    def estimate(segment: str, minutes: int = 30):
        m = need_model()
        fork, now, _ = twin()._fork()
        return run(lambda: forecast.estimate(m, fork, now, segment, max(5, min(minutes, 240))))

    @app.get("/api/ai/rank")
    def rank(minutes: int = 30):
        m = need_model()
        fork, now, _ = twin()._fork()
        return forecast.rank(m, fork, now, max(5, min(minutes, 240)))

    # ---- changing ----

    @app.post("/api/scenario", dependencies=[Guard])
    def new_scenario(r: ScenarioReq):
        if r.trains > s.max_trains:
            raise HTTPException(422, f"at most {s.max_trains} trains")
        old = app.state.twin
        journal = Journal(s.data_dir / "journal.jsonl") if s.persist else None
        fresh = run(lambda: Twin(s, r.network, r.trains, r.seed, r.columns, journal))
        fresh.listeners = old.listeners
        old.listeners = []
        app.state.twin = fresh
        fresh._changed("scenario")
        return fresh.state()

    @app.post("/api/disrupt", dependencies=[Guard])
    def disrupt(d: DisruptReq):
        t = twin()
        conflicts = run(lambda: t.disrupt(**d.model_dump()))
        return {"conflicts": conflicts, **t.state()}

    @app.post("/api/ingest", dependencies=[Guard])
    def ingest(b: IngestReq):
        """Incidents from outside, in the format of feed.py. Bad events are reported, not fatal."""
        t = twin()
        results = [t.apply_event(e.model_dump(exclude_none=True), "api") for e in b.events]
        return {"applied": sum(r["applied"] for r in results), "ignored": [{"error": r["error"], "event": r["event"]} for r in results if not r["applied"]]}

    @app.post("/api/lift", dependencies=[Guard])
    def lift(segments: list[str]):
        return {"lifted": run(lambda: twin().lift(segments))}

    @app.post("/api/advise", dependencies=[Guard], status_code=202)
    def advise():
        return twin().advise()

    @app.post("/api/propose", dependencies=[Guard])
    def propose():
        """The same as /api/advise, but waits for the answer. Convenient for scripts."""
        t = twin()
        t.advise()
        job = t.wait_for_advice()
        if job["status"] == "failed":
            raise HTTPException(409, job["error"])
        return t.state()

    @app.post("/api/commit/{method}", dependencies=[Guard])
    def commit(method: str):
        t = twin()
        run(lambda: t.commit(method))
        return t.state()

    @app.post("/api/clock", dependencies=[Guard])
    def clock(c: ClockReq):
        t = twin()

        def go():
            if c.jump_to is not None:
                if c.jump_to < t.clock:
                    raise ValueError("the clock only moves forward")
                t.advance_to(min(c.jump_to, t.horizon))
            t.play(c.playing, c.speed)

        run(go)
        return {"clock": int(t.clock), "playing": t.playing, "speed": t.speed}

    @app.post("/api/live", dependencies=[Guard])
    def live(r: LiveReq):
        t = twin()
        if r.enabled:
            t.go_live(True, r.seed, r.intensity)
        else:
            t.live = False
            t._changed("live")
        return {"live": t.live}

    @app.post("/api/flags", dependencies=[Guard])
    def flags(f: FlagsReq):
        t = twin()
        with t.lock:
            if f.auto_advise is not None:
                t.auto_advise = f.auto_advise
            if f.autopilot is not None:
                t.autopilot = f.autopilot
            t._changed("flags")
        return {"auto_advise": t.auto_advise, "autopilot": t.autopilot}

    # ---- live updates ----

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        origin = sock.headers.get("origin")
        if origin and not (origin.split("//", 1)[-1] == sock.headers.get("host") or origin in s.cors_origins):
            await sock.close(code=1008)  # another website's page may not listen in
            return
        await sock.accept()
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        hub.clients.add(q)
        t = app.state.twin
        try:
            await sock.send_json({"type": "hello", "rev": t.rev, "clock": int(t.clock)})
            while True:
                await sock.send_json(await q.get())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.clients.discard(q)

    # ---- the screen ----

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=WEB), name="static")
    return app
