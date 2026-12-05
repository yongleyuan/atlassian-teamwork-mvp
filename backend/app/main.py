"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import auth, health
from app.config import Settings, get_settings
from app.db import get_engine
from app.logging_setup import configure_logging
from app.middleware import ApiRateLimitMiddleware, SecurityHeadersMiddleware
from app.ratelimit import RateLimiter


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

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

    # Order: last added runs first.
    app.add_middleware(ApiRateLimitMiddleware, settings=settings)
    app.add_middleware(SecurityHeadersMiddleware, settings=settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    return app


app = create_app()
