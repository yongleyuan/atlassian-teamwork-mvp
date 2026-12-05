"""Liveness / readiness probes (spec §10.6). Responses never contain secrets."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.db import check_database

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live() -> dict[str, str]:
    """Process is up. No dependencies checked."""
    return {"status": "ok"}


@router.get("/health/ready")
def ready() -> JSONResponse:
    """Ready to serve traffic: the database answers. Only booleans are exposed."""
    db_ok = check_database()
    body = {"status": "ok" if db_ok else "unavailable", "checks": {"database": db_ok}}
    return JSONResponse(body, status_code=200 if db_ok else 503)
