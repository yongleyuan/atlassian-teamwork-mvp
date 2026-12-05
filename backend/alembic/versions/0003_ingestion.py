"""Ingestion: uploaded local files, entity resource keys, trace retention function.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-05
"""

import os
import re

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SCHEMA = r"""
CREATE TABLE local_files (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  data_source_id UUID NOT NULL,
  filename VARCHAR(255) NOT NULL,
  content BYTEA NOT NULL,
  sha256 VARCHAR(64) NOT NULL,
  size_bytes INTEGER NOT NULL,
  uploaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_local_file_name UNIQUE (data_source_id, filename),
  CONSTRAINT fk_local_file_source_same_user FOREIGN KEY (data_source_id, user_id)
    REFERENCES data_sources (id, user_id) ON DELETE CASCADE
);

ALTER TABLE entities ADD COLUMN resource_key VARCHAR(255) NOT NULL DEFAULT '';
CREATE INDEX ix_entities_source_resource ON entities (user_id, source_id, resource_key);

-- Retention housekeeping for the worker (cross-user, so SECURITY DEFINER; see ADR-004).
CREATE FUNCTION prune_expired_traces(p_days INTEGER)
RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE n INTEGER;
BEGIN
  DELETE FROM traces WHERE started_at < now() - make_interval(days => p_days);
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$$;
REVOKE EXECUTE ON FUNCTION prune_expired_traces(INTEGER) FROM PUBLIC;
"""


def upgrade() -> None:
    op.execute(SCHEMA)
    op.execute("ALTER TABLE local_files ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY local_files_owner_isolation ON local_files "
        "USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid) "
        "WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)"
    )
    app_role = os.environ.get("DATABASE_APP_ROLE", "teamwork_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", app_role):
        raise ValueError(f"Invalid DATABASE_APP_ROLE: {app_role!r}")
    op.execute(
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_role}') THEN
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON local_files TO {app_role}';
            EXECUTE 'GRANT EXECUTE ON FUNCTION prune_expired_traces(INTEGER) TO {app_role}';
          END IF;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS prune_expired_traces(INTEGER)")
    op.execute("DROP INDEX IF EXISTS ix_entities_source_resource")
    op.execute("ALTER TABLE entities DROP COLUMN IF EXISTS resource_key")
    op.execute("DROP TABLE IF EXISTS local_files")
