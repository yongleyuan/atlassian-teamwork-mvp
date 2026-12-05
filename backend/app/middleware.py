"""HTTP hardening middleware (spec §10.7)."""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import Settings
from app.telemetry import metrics
from app.telemetry.tracing import reset_request_id, set_request_id


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, settings: Settings) -> None:  # noqa: ANN001
        super().__init__(app)
        self.settings = settings

    async def dispatch(self, request: Request, call_next) -> Response:  # noqa: ANN001
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        # no-referrer: OAuth codes/state in our URLs never leak to third parties via Referer.
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        if self.settings.is_production:
            h.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response


class ApiRateLimitMiddleware(BaseHTTPMiddleware):
    """Coarse per-IP limit on all /api/ calls; stricter per-route limits live in deps."""

    def __init__(self, app, settings: Settings) -> None:  # noqa: ANN001
        super().__init__(app)
        self.settings = settings

    async def dispatch(self, request: Request, call_next) -> Response:  # noqa: ANN001
        if request.url.path.startswith("/api/"):
            limiter = request.app.state.rate_limiter
            ip = request.client.host if request.client else ""
            key = f"api:{ip}"
            if not limiter.hit(key, self.settings.api_rate_limit_per_minute):
                return JSONResponse(
                    {"detail": "Too many requests"},
                    status_code=429,
                    headers={"Retry-After": str(limiter.retry_after(key))},
                )
        return await call_next(request)


_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
access_log = logging.getLogger("app.access")


class RequestContextMiddleware(BaseHTTPMiddleware):
    """Request id propagation, access log and HTTP metrics.

    * Accepts a well-formed inbound ``X-Request-ID`` (e.g. from a reverse proxy) or mints one;
      echoes it on the response so a user-reported problem can be matched to logs and traces.
    * The access log records method, *route template*, status and duration — never the query
      string, which can carry OAuth ``code``/``state``.
    """

    async def dispatch(self, request: Request, call_next) -> Response:  # noqa: ANN001
        inbound = request.headers.get("x-request-id", "")
        request_id = inbound if _REQUEST_ID_RE.match(inbound) else uuid.uuid4().hex
        token = set_request_id(request_id)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            elapsed = time.perf_counter() - started
            route = request.scope.get("route")
            template = getattr(route, "path", "unmatched")
            metrics.HTTP_REQUESTS.labels(request.method, template, str(status)).inc()
            metrics.HTTP_LATENCY.labels(request.method, template).observe(elapsed)
            if template not in ("/health/live", "/health/ready", "/metrics"):
                access_log.info(
                    "%s %s -> %s (%.1fms)",
                    request.method,
                    template,
                    status,
                    elapsed * 1000,
                    extra={
                        "telemetry": {
                            "type": "access",
                            "method": request.method,
                            "route": template,
                            "status": status,
                            "duration_ms": round(elapsed * 1000, 3),
                        }
                    },
                )
            reset_request_id(token)
