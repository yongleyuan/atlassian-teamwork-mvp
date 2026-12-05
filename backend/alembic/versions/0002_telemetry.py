"""Telemetry: persisted traces and spans for step-level review; trace link on sync jobs.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05
"""

import os
import re

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SCHEMA = r"""
CREATE TABLE traces (
  trace_id VARCHAR(32) PRIMARY KEY,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind VARCHAR(30) NOT NULL,
  name VARCHAR(200) NOT NULL,
  status VARCHAR(10) NOT NULL,
  error TEXT NOT NULL DEFAULT '',
  started_at TIMESTAMPTZ NOT NULL,
  duration_ms DOUBLE PRECISION NOT NULL,
  span_count INTEGER NOT NULL DEFAULT 1,
  attributes JSONB NOT NULL DEFAULT '{}',
  CONSTRAINT uq_trace_id_user UNIQUE (trace_id, user_id)
);
CREATE INDEX ix_traces_user_started ON traces (user_id, started_at);
CREATE INDEX ix_traces_user_kind ON traces (user_id, kind, started_at);

CREATE TABLE trace_spans (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  trace_id VARCHAR(32) NOT NULL,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  span_id VARCHAR(16) NOT NULL,
  parent_span_id VARCHAR(16),
  name VARCHAR(200) NOT NULL,
  status VARCHAR(10) NOT NULL,
  error TEXT NOT NULL DEFAULT '',
  started_at TIMESTAMPTZ NOT NULL,
  duration_ms DOUBLE PRECISION NOT NULL,
  attributes JSONB NOT NULL DEFAULT '{}',
  events JSONB NOT NULL DEFAULT '[]',
  CONSTRAINT uq_span_per_trace UNIQUE (trace_id, span_id),
  CONSTRAINT fk_span_trace_same_user FOREIGN KEY (trace_id, user_id)
    REFERENCES traces (trace_id, user_id) ON DELETE CASCADE
);
CREATE INDEX ix_spans_trace ON trace_spans (trace_id, started_at);

ALTER TABLE sync_jobs ADD COLUMN trace_id VARCHAR(32) NOT NULL DEFAULT '';
"""


def upgrade() -> None:
    op.execute(SCHEMA)
    for table in ("traces", "trace_spans"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner_isolation ON {table} "
            f"USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid) "
            f"WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)"
        )
    app_role = os.environ.get("DATABASE_APP_ROLE", "teamwork_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", app_role):
        raise ValueError(f"Invalid DATABASE_APP_ROLE: {app_role!r}")
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_role}') THEN
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON traces, trace_spans TO {app_role}';
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE sync_jobs DROP COLUMN IF EXISTS trace_id")
    op.execute("DROP TABLE IF EXISTS trace_spans")
    op.execute("DROP TABLE IF EXISTS traces")
