"""FastAPI application entry point."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest
from starlette.responses import Response

from auth import seed_default_users
from config import settings
from db import AsyncSessionLocal, engine
from routes import (
    analysis_router, auth_router, compliance_router, drift_router,
    infrastructure_router, nl_to_iac_router, policy_router,
)

structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ],
    wrapper_class=structlog.make_filtering_bound_logger(getattr(logging, settings.log_level)),
    logger_factory=structlog.PrintLoggerFactory(),
)
log = structlog.get_logger()

REQUEST_COUNT = Counter("http_requests_total", "Total HTTP requests", ["method", "endpoint", "status"])
REQUEST_LATENCY = Histogram("http_request_duration_seconds", "HTTP request latency", ["method", "endpoint"])
SCAN_COUNT = Counter("infrastructure_scans_total", "Scans performed", ["provider", "status"])
DRIFT_EVENTS = Counter("drift_events_total", "Drift events detected", ["severity"])
COMPLIANCE_FINDINGS = Counter("compliance_findings_total", "Compliance findings", ["status"])
COMPLIANCE_SCORE = Gauge("compliance_score", "Current compliance score (0-100)")
GNN_CONFIDENCE = Histogram(
    "gnn_prediction_confidence",
    "GNN prediction confidence distribution",
    buckets=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0],)


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("starting_application", env=settings.app_env, version=settings.app_version)
    _setup_tracing()
    async with AsyncSessionLocal() as session:
        await seed_default_users(session)
    log.info("application_ready")
    yield
    log.info("shutting_down")
    await engine.dispose()


def _setup_tracing() -> None:
    try:
        resource = Resource.create({"service.name": settings.otel_service_name, "service.version": settings.app_version})
        provider = TracerProvider(resource=resource)
        if settings.otel_exporter_otlp_endpoint:
            try:
                exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint, insecure=True)
                provider.add_span_processor(BatchSpanProcessor(exporter))
            except Exception as e:
                log.warning("otel_exporter_failed", error=str(e))
        trace.set_tracer_provider(provider)
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine)
        RedisInstrumentor().instrument()
        HTTPXClientInstrumentor().instrument()
    except Exception as e:
        log.warning("tracing_setup_failed", error=str(e))


app = FastAPI(
    title="IaC Drift Detector",
    version=settings.app_version,
    description="Autonomous IaC Generator & Drift Detector",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_correlation_id(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID", str(uuid4()))
    structlog.contextvars.bind_contextvars(correlation_id=correlation_id, path=request.url.path)
    with REQUEST_LATENCY.labels(method=request.method, endpoint=request.url.path).time():
        response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    REQUEST_COUNT.labels(method=request.method, endpoint=request.url.path, status=response.status_code).inc()
    return response


# Register all routers
app.include_router(auth_router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(infrastructure_router, prefix="/api/v1/infrastructure", tags=["infrastructure"])
app.include_router(drift_router, prefix="/api/v1/drift", tags=["drift"])
app.include_router(compliance_router, prefix="/api/v1/compliance", tags=["compliance"])
app.include_router(analysis_router, prefix="/api/v1/analysis", tags=["analysis"])
app.include_router(nl_to_iac_router, prefix="/api/v1/nl-to-iac", tags=["nl-to-iac"])
app.include_router(policy_router, prefix="/api/v1/policies", tags=["policies"])


@app.get("/health", tags=["system"])
async def health():
    return {"status": "ok", "version": settings.app_version, "env": settings.app_env}


@app.get("/metrics", tags=["system"])
async def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/", tags=["system"])
async def root():
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": "/health",
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    log.error("unhandled_exception", error=str(exc), exc_info=True)
    return JSONResponse(status_code=500, content={"detail": "Internal server error", "type": type(exc).__name__})
