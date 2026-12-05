"""Liveness / readiness probes (spec §10.6). Responses never contain secrets."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health/live")
def live() -> dict[str, str]:
    """Process is up. No dependencies checked."""
    return {"status": "ok"}
