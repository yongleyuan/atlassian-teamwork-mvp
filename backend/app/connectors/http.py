"""Shared HTTP helper for provider REST APIs: retries, rate limits, error mapping.

* 429 and 5xx are retried (``Retry-After`` honoured, capped; otherwise
  exponential backoff), at most ``max_retries`` times.
* 401/403 → :class:`ProviderError` (403 on a single item → :class:`ItemNotAccessible`).
* 404 → :class:`ItemNotFound`, so callers can record a per-item error and move on.
* Response bodies are never put into exception messages (they may echo data).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import httpx

from app.integrations.providers import HTTP_TIMEOUT, ProviderError
from app.telemetry.tracing import span


class ItemNotFound(ProviderError):
    pass


class ItemNotAccessible(ProviderError):
    pass


MAX_RETRY_AFTER = 30.0


def request_with_retry(
    http: httpx.Client,
    method: str,
    url: str,
    *,
    token: str,
    params: dict[str, Any] | None = None,
    json: Any = None,
    max_retries: int = 3,
    sleep: Callable[[float], None] = time.sleep,
    span_name: str = "provider.http",
    max_bytes: int | None = None,
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    attempt = 0
    with span(span_name, method=method) as sp:
        while True:
            try:
                resp = http.request(
                    method, url, params=params, json=json, headers=headers, timeout=HTTP_TIMEOUT
                )
            except httpx.HTTPError as exc:
                if attempt >= max_retries:
                    raise ProviderError(f"network error calling provider: {type(exc).__name__}") from exc
                attempt += 1
                sp.event("retry", reason=type(exc).__name__, attempt=attempt)
                sleep(min(2**attempt, MAX_RETRY_AFTER))
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt >= max_retries:
                    sp.set(status_code=resp.status_code, attempts=attempt + 1)
                    raise ProviderError(f"provider returned {resp.status_code} after {attempt + 1} attempts")
                attempt += 1
                retry_after = resp.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2**attempt
                sp.event(
                    "retry",
                    status_code=resp.status_code,
                    attempt=attempt,
                    delay_s=min(delay, MAX_RETRY_AFTER),
                )
                sleep(min(delay, MAX_RETRY_AFTER))
                continue

            sp.set(status_code=resp.status_code, attempts=attempt + 1)
            if resp.status_code == 404:
                raise ItemNotFound("not found")
            if resp.status_code == 403:
                raise ItemNotAccessible("access denied by provider")
            if resp.status_code == 401:
                raise ProviderError("provider rejected the access token (401)")
            if resp.status_code >= 400:
                raise ProviderError(f"provider returned {resp.status_code}")
            if max_bytes is not None and len(resp.content) > max_bytes:
                raise ItemNotAccessible(f"content larger than {max_bytes} bytes")
            return resp
