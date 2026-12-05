"""Initial schema: auth, integrations, graph, chunks, jobs, chat + Row-Level Security.

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

import os
import re

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

RLS_TABLES = (
    "oauth_states",
    "oauth_connections",
    "data_sources",
    "selected_resources",
    "entities",
    "entity_aliases",
    "relationships",
    "document_chunks",
    "sync_jobs",
    "chat_messages",
)

SCHEMA = r"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- ------------------------------------------------------------------ auth
CREATE TABLE users (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  email VARCHAR(320) NOT NULL,
  display_name VARCHAR(200) NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  email_verified_at TIMESTAMPTZ,
  failed_login_count INTEGER NOT NULL DEFAULT 0,
  locked_until TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email));

CREATE TABLE sessions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash VARCHAR(64) NOT NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ NOT NULL,
  revoked_at TIMESTAMPTZ,
  user_agent VARCHAR(400) NOT NULL DEFAULT '',
  ip_address VARCHAR(64) NOT NULL DEFAULT ''
);

CREATE TABLE email_verification_tokens (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash VARCHAR(64) NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE audit_events (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID REFERENCES users(id) ON DELETE SET NULL,
  event_type VARCHAR(80) NOT NULL,
  details JSONB NOT NULL DEFAULT '{}',
  ip_address VARCHAR(64) NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ------------------------------------------------------------------ integrations
CREATE TABLE oauth_states (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  session_id UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  provider VARCHAR(20) NOT NULL,
  state_hash VARCHAR(64) NOT NULL UNIQUE,
  expires_at TIMESTAMPTZ NOT NULL,
  used_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE oauth_connections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider VARCHAR(20) NOT NULL,
  external_account_id VARCHAR(255) NOT NULL,
  account_label VARCHAR(320) NOT NULL DEFAULT '',
  scopes TEXT NOT NULL DEFAULT '',
  status VARCHAR(20) NOT NULL DEFAULT 'active',
  access_token_enc BYTEA,
  refresh_token_enc BYTEA,
  access_expires_at TIMESTAMPTZ,
  token_version INTEGER NOT NULL DEFAULT 0,
  last_refreshed_at TIMESTAMPTZ,
  last_error TEXT NOT NULL DEFAULT '',
  attributes JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_conn_user_provider_account UNIQUE (user_id, provider, external_account_id),
  CONSTRAINT uq_conn_id_user UNIQUE (id, user_id)
);

CREATE TABLE data_sources (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  connection_id UUID,
  source_type VARCHAR(20) NOT NULL,
  name VARCHAR(300) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'idle',
  is_synthetic BOOLEAN NOT NULL DEFAULT false,
  config JSONB NOT NULL DEFAULT '{}',
  last_synced_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_source_id_user UNIQUE (id, user_id),
  CONSTRAINT fk_source_connection_same_user FOREIGN KEY (connection_id, user_id)
    REFERENCES oauth_connections (id, user_id) ON DELETE CASCADE
);

CREATE TABLE selected_resources (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  data_source_id UUID NOT NULL,
  resource_type VARCHAR(30) NOT NULL,
  external_id VARCHAR(255) NOT NULL,
  display_name VARCHAR(500) NOT NULL DEFAULT '',
  attributes JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_resource_per_source UNIQUE (data_source_id, resource_type, external_id),
  CONSTRAINT fk_resource_source_same_user FOREIGN KEY (data_source_id, user_id)
    REFERENCES data_sources (id, user_id) ON DELETE CASCADE
);

-- ------------------------------------------------------------------ graph
CREATE TABLE entities (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  source_id UUID,
  external_id VARCHAR(500) NOT NULL,
  entity_type VARCHAR(30) NOT NULL,
  title TEXT NOT NULL,
  content TEXT NOT NULL DEFAULT '',
  source_url TEXT NOT NULL DEFAULT '',
  attributes JSONB NOT NULL DEFAULT '{}',
  content_hash VARCHAR(64) NOT NULL DEFAULT '',
  last_sync_job_id UUID,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_entity_id_user UNIQUE (id, user_id),
  CONSTRAINT fk_entity_source_same_user FOREIGN KEY (source_id, user_id)
    REFERENCES data_sources (id, user_id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX uq_entity_sourced ON entities (user_id, source_id, external_id) WHERE source_id IS NOT NULL;
CREATE UNIQUE INDEX uq_entity_shared ON entities (user_id, entity_type, external_id) WHERE source_id IS NULL;
CREATE INDEX ix_entities_user_type ON entities (user_id, entity_type);
CREATE INDEX ix_entities_title_trgm ON entities USING gin (title gin_trgm_ops);

CREATE TABLE entity_aliases (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  entity_id UUID NOT NULL,
  alias_type VARCHAR(40) NOT NULL,
  alias_value VARCHAR(500) NOT NULL,
  CONSTRAINT uq_alias_per_user UNIQUE (user_id, alias_type, alias_value),
  CONSTRAINT fk_alias_entity_same_user FOREIGN KEY (entity_id, user_id)
    REFERENCES entities (id, user_id) ON DELETE CASCADE
);

CREATE TABLE relationships (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  from_entity_id UUID NOT NULL,
  to_entity_id UUID NOT NULL,
  relation_type VARCHAR(30) NOT NULL,
  source_id UUID,
  provenance JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_relationship UNIQUE (from_entity_id, to_entity_id, relation_type),
  CONSTRAINT fk_rel_from_same_user FOREIGN KEY (from_entity_id, user_id)
    REFERENCES entities (id, user_id) ON DELETE CASCADE,
  CONSTRAINT fk_rel_to_same_user FOREIGN KEY (to_entity_id, user_id)
    REFERENCES entities (id, user_id) ON DELETE CASCADE,
  CONSTRAINT fk_rel_source_same_user FOREIGN KEY (source_id, user_id)
    REFERENCES data_sources (id, user_id) ON DELETE CASCADE,
  CONSTRAINT ck_rel_not_self CHECK (from_entity_id <> to_entity_id)
);
CREATE INDEX ix_rel_from ON relationships (user_id, from_entity_id);
CREATE INDEX ix_rel_to ON relationships (user_id, to_entity_id);

CREATE TABLE document_chunks (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  entity_id UUID NOT NULL,
  chunk_index INTEGER NOT NULL,
  content TEXT NOT NULL,
  embedding vector,
  embedding_model VARCHAR(120) NOT NULL DEFAULT '',
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
  attributes JSONB NOT NULL DEFAULT '{}',
  CONSTRAINT uq_chunk_position UNIQUE (entity_id, chunk_index),
  CONSTRAINT fk_chunk_entity_same_user FOREIGN KEY (entity_id, user_id)
    REFERENCES entities (id, user_id) ON DELETE CASCADE
);
CREATE INDEX ix_chunks_tsv ON document_chunks USING gin (tsv);
CREATE INDEX ix_chunks_user_model ON document_chunks (user_id, embedding_model);
CREATE INDEX ix_chunks_content_trgm ON document_chunks USING gin (content gin_trgm_ops);

-- ------------------------------------------------------------------ jobs & chat
CREATE TABLE sync_jobs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  data_source_id UUID NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'queued',
  trigger VARCHAR(20) NOT NULL DEFAULT 'manual',
  attempts INTEGER NOT NULL DEFAULT 0,
  worker_id VARCHAR(120) NOT NULL DEFAULT '',
  stats JSONB NOT NULL DEFAULT '{}',
  error TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at TIMESTAMPTZ,
  heartbeat_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  CONSTRAINT fk_job_source_same_user FOREIGN KEY (data_source_id, user_id)
    REFERENCES data_sources (id, user_id) ON DELETE CASCADE,
  CONSTRAINT ck_job_status CHECK (status IN ('queued','running','succeeded','failed','cancelled'))
);
CREATE INDEX ix_jobs_status_created ON sync_jobs (status, created_at);

CREATE TABLE chat_messages (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  conversation_id UUID NOT NULL,
  role VARCHAR(20) NOT NULL,
  content TEXT NOT NULL,
  citations JSONB NOT NULL DEFAULT '[]',
  attributes JSONB NOT NULL DEFAULT '{}',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_chat_conversation ON chat_messages (user_id, conversation_id, created_at);

-- ------------------------------------------------------------------ worker helpers
-- The worker connects as the RLS-restricted app role, so it cannot see other
-- users' queued jobs. These SECURITY DEFINER functions (owned by the admin
-- role, which is exempt from RLS because RLS is not FORCEd) expose exactly the
-- minimum cross-user operations: claim one job, and requeue stale ones.
CREATE FUNCTION claim_sync_job(p_worker TEXT)
RETURNS TABLE (job_id UUID, job_user_id UUID)
LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  UPDATE sync_jobs j
     SET status = 'running', worker_id = p_worker, attempts = j.attempts + 1,
         started_at = now(), heartbeat_at = now()
   WHERE j.id = (
         SELECT id FROM sync_jobs
          WHERE status = 'queued'
          ORDER BY created_at
          FOR UPDATE SKIP LOCKED
          LIMIT 1)
  RETURNING j.id, j.user_id;
$$;

CREATE FUNCTION requeue_stale_sync_jobs(p_stale_after INTERVAL, p_max_attempts INTEGER)
RETURNS INTEGER
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE n INTEGER;
BEGIN
  UPDATE sync_jobs SET status = 'failed', finished_at = now(),
         error = 'worker heartbeat lost; max attempts reached'
   WHERE status = 'running' AND heartbeat_at < now() - p_stale_after AND attempts >= p_max_attempts;
  UPDATE sync_jobs SET status = 'queued', worker_id = ''
   WHERE status = 'running' AND heartbeat_at < now() - p_stale_after AND attempts < p_max_attempts;
  GET DIAGNOSTICS n = ROW_COUNT;
  RETURN n;
END;
$$;
"""


def upgrade() -> None:
    op.execute(SCHEMA)

    # Row-Level Security: every user-data table is visible only to the user
    # whose id is in the transaction-local setting app.current_user_id.
    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner_isolation ON {table} "
            f"USING (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid) "
            f"WITH CHECK (user_id = NULLIF(current_setting('app.current_user_id', true), '')::uuid)"
        )

    app_role = os.environ.get("DATABASE_APP_ROLE", "teamwork_app")
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", app_role):
        raise ValueError(f"Invalid DATABASE_APP_ROLE: {app_role!r}")
    op.execute(  # app_role validated above; identifiers cannot be bind parameters
        f"""
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{app_role}') THEN
            EXECUTE 'GRANT USAGE ON SCHEMA public TO {app_role}';
            EXECUTE 'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app_role}';
            EXECUTE 'REVOKE ALL ON alembic_version FROM {app_role}';
            EXECUTE 'GRANT EXECUTE ON FUNCTION claim_sync_job(TEXT) TO {app_role}';
            EXECUTE 'GRANT EXECUTE ON FUNCTION requeue_stale_sync_jobs(INTERVAL, INTEGER) TO {app_role}';
          END IF;
        END $$;
        """
    )
    op.execute("REVOKE EXECUTE ON FUNCTION claim_sync_job(TEXT) FROM PUBLIC")
    op.execute("REVOKE EXECUTE ON FUNCTION requeue_stale_sync_jobs(INTERVAL, INTEGER) FROM PUBLIC")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS requeue_stale_sync_jobs(INTERVAL, INTEGER)")
    op.execute("DROP FUNCTION IF EXISTS claim_sync_job(TEXT)")
    for table in (
        "chat_messages",
        "sync_jobs",
        "document_chunks",
        "relationships",
        "entity_aliases",
        "entities",
        "selected_resources",
        "data_sources",
        "oauth_connections",
        "oauth_states",
        "audit_events",
        "email_verification_tokens",
        "sessions",
        "users",
    ):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
