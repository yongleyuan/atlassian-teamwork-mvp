"""In-process sliding-window rate limiter (spec §10.7: rate limiting, brute-force protection).

Good enough for a single API instance. A multi-instance deployment should
move the counters to a shared store (or rely on the reverse proxy's limiter);
the interface stays the same.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, clock=time.monotonic) -> None:  # noqa: ANN001
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window_seconds: float = 60.0) -> bool:
        """Record one hit; return ``False`` if ``key`` exceeded ``limit`` in the window."""
        now = self._clock()
        with self._lock:
            bucket = self._hits[key]
            while bucket and now - bucket[0] >= window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    def retry_after(self, key: str, window_seconds: float = 60.0) -> int:
        with self._lock:
            bucket = self._hits.get(key)
            if not bucket:
                return 0
            return max(1, int(window_seconds - (self._clock() - bucket[0])) + 1)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
