"""FastAPI application factory and versioned routes."""

from __future__ import annotations

import asyncio
import hashlib
import os
import random
import threading
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .cache import TTLCache
from .model_service import ModelService
from .repository import Repository
from .schemas import (
    AnalysisResponse, AnalyticsSummary, AnalyzeRequest, BatchAnalysisResponse,
    BatchAnalyzeRequest, FeedbackRequest, FeedbackResponse, HealthResponse, JobResponse,
)
from insightpulse_monitoring.metrics import MetricsRegistry

API_VERSION = "1.0.0"
MAX_TRACKED_CLIENTS = 10_000


def _fault_hit(rate: float, seed: str | None, request_id: str) -> bool:
    """With FAULT_SEED, whether a request fails depends only on (seed, X-Request-ID), so paired
    replays that send the same request IDs see exactly the same faults. Otherwise it is random."""
    if seed is None:
        return random.random() < rate
    digest = hashlib.sha256(f"{seed}:{request_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < rate


def _fault(spec: str | None) -> tuple[str, float] | None:
    """Test-only fault injection for canary drills: FAULT=errors:<rate 0-1> or FAULT=latency:<ms>."""
    if not spec:
        return None
    kind, _, value = spec.partition(":")
    if kind not in ("errors", "latency"):
        raise ValueError(f"unsupported FAULT {spec!r}")
    amount = float(value)
    if kind == "errors" and not 0 <= amount <= 1:
        raise ValueError("FAULT=errors rate must be within 0..1")
    return kind, amount


def create_app(database_path: Path | None = None, model_path: Path | None = None) -> FastAPI:
    repository = Repository(database_path or Path(os.getenv("INSIGHTPULSE_DB", "artifacts/insightpulse.db")))
    model = ModelService(model_path)
    summary_cache = TTLCache(5)
    metrics = MetricsRegistry()
    request_windows: dict[str, deque[float]] = defaultdict(deque)
    rate_lock = threading.Lock()
    rate_limit = int(os.getenv("INSIGHTPULSE_RATE_LIMIT_PER_MINUTE", "120"))  # 0 disables
    release_id = os.getenv("INSIGHTPULSE_RELEASE_ID", "unreleased")
    aspect_path = model_path or os.getenv("INSIGHTPULSE_ASPECT_MODEL_PATH")
    model_sha256 = (hashlib.sha256(Path(aspect_path).read_bytes()).hexdigest()
                    if aspect_path and Path(aspect_path).is_file() else None)
    fault = _fault(os.getenv("FAULT"))
    fault_seed = os.getenv("FAULT_SEED")
    # Render's proxies append to X-Forwarded-For but keep whatever the client sent,
    # so only the entries they added can be trusted. Counting from the right, entry
    # number `proxy_hops` is the visitor's address. Render adds three (measured
    # 2026-10-22) and sets RENDER=true in every service.
    proxy_hops = int(os.getenv("INSIGHTPULSE_TRUSTED_PROXY_HOPS", "3" if os.getenv("RENDER") else "0"))
    # Stored analyses hold whatever visitors typed, so they are not listed unless enabled.
    public_records = os.getenv("INSIGHTPULSE_PUBLIC_RECORDS", "false").lower() == "true"
    app = FastAPI(title="InsightPulse API", version=API_VERSION, docs_url="/docs")
    app.state.repository, app.state.model = repository, model
    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv("INSIGHTPULSE_CORS_ORIGINS", "http://localhost:5173").split(","),
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Request-ID"],
    )

    def client_address(request: Request) -> str:
        if proxy_hops:
            chain = [part.strip() for part in request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
            if len(chain) >= proxy_hops:
                return chain[-proxy_hops]
        return request.client.host if request.client else "unknown"

    @app.middleware("http")
    async def operational_middleware(request: Request, call_next):
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        client = client_address(request)
        now = monotonic()
        if rate_limit > 0:
            with rate_lock:
                if len(request_windows) > MAX_TRACKED_CLIENTS:
                    for idle in [ip for ip, w in request_windows.items() if not w or now - w[-1] > 60]:
                        del request_windows[idle]
                window = request_windows[client]
                while window and now - window[0] > 60:
                    window.popleft()
                if len(window) >= rate_limit:
                    return JSONResponse(status_code=429, content={"detail": "rate limit exceeded"}, headers={"X-Request-ID": request_id})
                window.append(now)
        started = monotonic()
        if fault and request.url.path.startswith("/api/v1/analyze"):
            if fault[0] == "latency":
                await asyncio.sleep(fault[1] / 1000)
            elif _fault_hit(fault[1], fault_seed, request_id):
                return JSONResponse(status_code=500, content={"detail": "injected fault"},
                                    headers={"X-Request-ID": request_id, "X-Model-Release": release_id})
        response = await call_next(request)
        # Label by route template (/api/v1/jobs/{job_id}), not the concrete path,
        # so per-ID requests do not create unbounded metric series.
        route = getattr(request.scope.get("route"), "path", "other")
        metrics.observe_request(request.method, route, response.status_code, monotonic() - started)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Model-Release"] = release_id
        response.headers["X-Process-Time-Ms"] = f"{(monotonic() - started) * 1000:.2f}"
        return response

    def analyze_one(payload: AnalyzeRequest) -> dict:
        primary, shadow = model.predict_with_shadow([payload.text])
        prediction = primary[0]
        metrics.observe_predictions(prediction)
        if shadow:
            metrics.observe_shadow(prediction, shadow[0])
        record = {
            "id": str(uuid.uuid4()), "text": payload.text, "source": payload.source,
            "product": payload.product, "created_at": datetime.now(UTC).isoformat(),
            "model_version": model.version, "predictions": prediction,
        }
        repository.save_analysis(record)
        summary_cache.clear()
        return record

    @app.get("/health", response_model=HealthResponse, tags=["operations"])
    def health() -> dict:
        return {"status": "ok", "api_version": API_VERSION, "model_version": model.version}

    @app.get("/release/current", tags=["operations"])
    def current_release() -> dict:
        return {"release_id": release_id, "model_sha256": model_sha256}

    @app.get("/ready", tags=["operations"])
    def ready() -> dict:
        if not repository.ping():
            raise HTTPException(503, "database unavailable")
        return {"status": "ready", "model_version": model.version}

    @app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
    def prometheus_metrics() -> str:
        return metrics.render()

    @app.post("/api/v1/analyze", response_model=AnalysisResponse, status_code=201, tags=["inference"])
    def analyze(payload: AnalyzeRequest) -> dict:
        return analyze_one(payload)

    @app.post("/api/v1/analyze/batch", response_model=BatchAnalysisResponse, status_code=201, tags=["inference"])
    def analyze_batch(payload: BatchAnalyzeRequest) -> dict:
        return {"analyses": [analyze_one(record) for record in payload.records]}

    def process_job(job_id: str, records: list[AnalyzeRequest]) -> None:
        # Jobs run in this process: a restart mid-job leaves it "running" for good.
        repository.update_job(job_id, "running", 0)
        completed = 0
        try:
            for record in records:
                analyze_one(record)
                completed += 1
                repository.update_job(job_id, "running", completed)
            repository.update_job(job_id, "completed", completed)
        except Exception as exc:  # surfaced through job status, logged by deployment
            # Records analyzed before the failure stay saved, so report them.
            repository.update_job(job_id, "failed", completed, str(exc)[:500])

    @app.post("/api/v1/jobs", response_model=JobResponse, status_code=202, tags=["jobs"])
    def create_job(payload: BatchAnalyzeRequest, background: BackgroundTasks) -> dict:
        job = repository.create_job(len(payload.records))
        background.add_task(process_job, job["id"], payload.records)
        return job

    @app.get("/api/v1/jobs/{job_id}", response_model=JobResponse, tags=["jobs"])
    def get_job(job_id: str) -> dict:
        job = repository.get_job(job_id)
        if not job:
            raise HTTPException(404, "job not found")
        return job

    @app.get("/api/v1/analyses", response_model=list[AnalysisResponse], tags=["analysis"])
    def list_analyses(limit: int = Query(100, ge=1, le=500), product: str | None = None) -> list[dict]:
        if not public_records:
            raise HTTPException(404, "stored analyses are not listed on this deployment")
        return repository.list_analyses(limit, product)

    @app.get("/api/v1/analyses/{analysis_id}", response_model=AnalysisResponse, tags=["analysis"])
    def get_analysis(analysis_id: str) -> dict:
        record = repository.get_analysis(analysis_id) if public_records else None
        if not record:
            raise HTTPException(404, "analysis not found")
        return record

    @app.get("/api/v1/analytics/summary", response_model=AnalyticsSummary, tags=["analytics"])
    def analytics() -> dict:
        cached = summary_cache.get()
        if cached is None:
            cached = repository.analytics()
            summary_cache.set(cached)
        return cached

    @app.post("/api/v1/feedback", response_model=FeedbackResponse, status_code=201, tags=["feedback"])
    def feedback(payload: FeedbackRequest) -> dict:
        if not repository.get_analysis(payload.analysis_id):
            raise HTTPException(404, "analysis not found")
        return repository.save_feedback(payload.analysis_id, payload.task, payload.corrected_label, payload.note)

    frontend = Path(os.getenv("INSIGHTPULSE_FRONTEND_DIST", "frontend/dist"))
    if frontend.exists():
        app.mount("/", StaticFiles(directory=frontend, html=True), name="dashboard")

    return app
