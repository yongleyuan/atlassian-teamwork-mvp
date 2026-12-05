"""FastAPI application factory."""

from __future__ import annotations

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import auth, chat, explore, health, integrations, resources, sources, telemetry
from app.config import Settings, get_settings
from app.connectors import register_all
from app.crypto import TokenCipher
from app.db import get_engine
from app.logging_setup import configure_logging
from app.middleware import ApiRateLimitMiddleware, RequestContextMiddleware, SecurityHeadersMiddleware
from app.ratelimit import RateLimiter
from app.telemetry.store import DatabaseSink
from app.telemetry.tracing import NullSink, set_sink


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)

    app = FastAPI(
        title="Teamwork Graph Lite API",
        version=__version__,
        description="Unified work-knowledge graph with hybrid search and cited AI answers.",
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.settings = settings
    app.state.engine = get_engine(settings.database_url)  # lazy: connects on first use
    app.state.rate_limiter = RateLimiter()
    app.state.token_cipher = TokenCipher.from_settings(settings)
    # One pooled client for provider calls; never follows redirects silently.
    app.state.http_client = httpx.Client(
        follow_redirects=False, headers={"User-Agent": "teamwork-graph-lite"}
    )
    register_all()  # connectors (lets tests/admin run jobs in-process too)
    set_sink(DatabaseSink(app.state.engine) if settings.telemetry_persist else NullSink())

    # Order: last added runs first.
    app.add_middleware(ApiRateLimitMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.add_middleware(RequestContextMiddleware)  # wraps limits/headers: every response gets a request id
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(telemetry.router)
    app.include_router(integrations.router)
    app.include_router(sources.router)
    app.include_router(resources.router)
    app.include_router(explore.router)
    app.include_router(chat.router)
    return app


app = create_app()
