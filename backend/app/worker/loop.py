"""Background worker: claims sync jobs and runs them under the owner's RLS context.

* ``claim_sync_job()`` (SECURITY DEFINER, ADR-004) hands out one queued job of
  any user, atomically (``FOR UPDATE SKIP LOCKED``) — many workers can run.
* Every job then runs inside ``user_session(job.user_id)`` only.
* Housekeeping every few minutes: requeue jobs whose worker died (heartbeat
  lost) and prune traces past the retention window.
* A heartbeat file (``/tmp/worker-alive``) lets the container healthcheck
  detect a hung worker.
"""

from __future__ import annotations

import contextlib
import logging
import os
import signal
import socket
import time
import uuid
from pathlib import Path

import httpx
from sqlalchemy import Engine, text

from app.config import Settings
from app.crypto import TokenCipher
from app.ingest.runner import SyncContext, run_job

log = logging.getLogger(__name__)

HEARTBEAT_FILE = Path(os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/worker-alive"))  # noqa: S108
STALE_AFTER = "10 minutes"
MAX_ATTEMPTS = 3
HOUSEKEEPING_EVERY = 300.0


class Worker:
    def __init__(self, engine: Engine, settings: Settings, poll_seconds: float = 2.0) -> None:
        self.engine = engine
        self.settings = settings
        self.poll_seconds = poll_seconds
        self.worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.cipher = TokenCipher.from_settings(settings)
        self.http = httpx.Client(follow_redirects=False, headers={"User-Agent": "teamwork-graph-lite-worker"})
        self._stop = False
        self._last_housekeeping = 0.0

    def stop(self, *_: object) -> None:
        log.info("worker %s stopping after current job", self.worker_id)
        self._stop = True

    def claim(self) -> tuple[uuid.UUID, uuid.UUID] | None:
        with self.engine.begin() as conn:
            row = conn.execute(
                text("SELECT job_id, job_user_id FROM claim_sync_job(:w)"), {"w": self.worker_id}
            ).first()
        return (row.job_id, row.job_user_id) if row else None

    def run_once(self) -> bool:
        """Claim and run at most one job. Returns True if a job was processed."""
        claimed = self.claim()
        if claimed is None:
            return False
        job_id, user_id = claimed
        log.info("worker %s running job %s", self.worker_id, job_id)
        ctx = SyncContext(self.engine, self.settings, self.http, self.cipher, user_id, job_id)
        status = run_job(ctx)
        log.info("job %s finished: %s", job_id, status)
        return True

    def housekeeping(self, force: bool = False) -> dict[str, int]:
        now = time.monotonic()
        if not force and now - self._last_housekeeping < HOUSEKEEPING_EVERY:
            return {}
        self._last_housekeeping = now
        with self.engine.begin() as conn:
            requeued = conn.execute(
                text("SELECT requeue_stale_sync_jobs(CAST(:i AS interval), :m)"),
                {"i": STALE_AFTER, "m": MAX_ATTEMPTS},
            ).scalar()
            pruned = conn.execute(
                text("SELECT prune_expired_traces(:d)"), {"d": self.settings.telemetry_retention_days}
            ).scalar()
        if requeued or pruned:
            log.info("housekeeping: requeued=%s pruned_traces=%s", requeued, pruned)
        return {"requeued": requeued or 0, "pruned_traces": pruned or 0}

    def beat(self) -> None:
        with contextlib.suppress(OSError):  # read-only FS etc.
            HEARTBEAT_FILE.touch()

    def run_forever(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        log.info("worker %s started", self.worker_id)
        while not self._stop:
            self.beat()
            try:
                self.housekeeping()
                if not self.run_once():
                    time.sleep(self.poll_seconds)
            except Exception:  # keep the loop alive on transient DB errors
                log.exception("worker loop error")
                time.sleep(self.poll_seconds * 2)
        self.http.close()
