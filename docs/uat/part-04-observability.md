# UAT — Part 04: Observability & telemetry

**Scope:** traces/spans for step-level review, structured logs with correlation ids, Prometheus metrics.
**Spec:** §10.7 (audit events, alerting, logs must not contain tokens/file contents);
product requirement: *detailed telemetry for intermediate-step observability for later review*.
**Guide:** [docs/observability.md](../observability.md)

## Setup

As in Part 03 (API against the test DB). For JSON logs start with `LOG_FORMAT=json`.

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-04-01 | Must | **Given** any API call, **then** the response has an `X-Request-ID` header and the matching log line contains the same `request_id`. |
| UAT-04-02 | Must | **Given** a proxy sends `X-Request-ID: abc-123`, **then** the API reuses it; a malformed value (too long / odd characters) is replaced by a fresh id. |
| UAT-04-03 | Must | **Given** a request to a URL with `?code=…&state=…`, **when** I read the access log, **then** it shows only the route template — neither value appears. |
| UAT-04-04 | Must | **Given** an instrumented operation ran for me, **when** I call `GET /api/telemetry/traces`, **then** I see it with kind, status, duration and span count. |
| UAT-04-05 | Must | **Given** a trace id, **when** I call `GET /api/telemetry/traces/{id}`, **then** I get every step with parent links, `offset_ms`, `duration_ms`, status, error and attributes — enough to reconstruct the order and timing of all intermediate steps. |
| UAT-04-06 | Must | **Given** user B, **when** B requests user A's trace id, **then** B gets 404 and A's traces never appear in B's list. |
| UAT-04-07 | Must | **Given** a step that fails, **then** its span and the root trace show `status=error` with the exception type and message. |
| UAT-04-08 | Must | **Given** instrumentation that passes a token/secret/password as an attribute, **then** it is stored as `[REDACTED]`. |
| UAT-04-09 | Must | **Given** `/metrics`, **then** it lists `http_requests_total` and `span_duration_seconds`; with `METRICS_TOKEN` set it requires the bearer token; in production without a token it is 404. |
| UAT-04-10 | Should | **Given** `LOG_FORMAT=json`, **then** each stdout line is valid JSON with `ts, level, logger, msg, request_id, trace_id`. |
| UAT-04-11 | Should | **Given** traces older than `TELEMETRY_RETENTION_DAYS`, **when** housekeeping runs, **then** they and their spans are removed. |
