"""Prometheus metrics. Exposed at ``/metrics`` (see ``app.api.telemetry``).

Label values are always low-cardinality (route templates, provider names,
status words) — never user ids, emails, queries or raw URLs.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram

REGISTRY = CollectorRegistry(auto_describe=True)

_LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60)

HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=_LATENCY_BUCKETS,
    registry=REGISTRY,
)
SPAN_DURATION = Histogram(
    "span_duration_seconds",
    "Duration of traced steps (one series per span name)",
    ["name", "status"],
    buckets=_LATENCY_BUCKETS,
    registry=REGISTRY,
)
OAUTH_REFRESH = Counter(
    "oauth_token_refresh_total",
    "Provider token refresh attempts",
    ["provider", "outcome"],  # refreshed | reused | reauth_required | error
    registry=REGISTRY,
)
SYNC_JOBS = Counter("sync_jobs_total", "Finished sync jobs", ["source_type", "status"], registry=REGISTRY)
SYNC_ITEMS = Counter(
    "sync_items_total",
    "Items processed by sync jobs",
    ["source_type", "outcome"],  # created | updated | unchanged | deleted | failed
    registry=REGISTRY,
)
LLM_TOKENS = Counter("llm_tokens_total", "LLM tokens consumed", ["provider", "kind"], registry=REGISTRY)
RETRIEVAL_RESULTS = Histogram(
    "retrieval_candidates",
    "Candidates returned per retrieval channel",
    ["channel"],
    buckets=(0, 1, 2, 3, 5, 8, 10, 20, 50),
    registry=REGISTRY,
)
