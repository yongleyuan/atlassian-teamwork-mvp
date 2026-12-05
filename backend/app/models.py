"""ORM models. The authoritative DDL (incl. RLS policies) lives in Alembic
migrations; ``tests/db/test_schema.py`` fails if the two drift apart.

Isolation rules (spec §5.3, §10.3):

* every user-data row carries a NOT NULL ``user_id``;
* entities expose ``UNIQUE (id, user_id)`` and every table that points at an
  entity uses a **composite** foreign key ``(entity_id, user_id)``, so the
  database itself rejects a relationship/chunk/alias that crosses users;
* Row-Level Security (see migration) filters every query by
  ``app.current_user_id``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, uuid.UUID: UUID(as_uuid=True)}


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _owner() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)


# --------------------------------------------------------------------------- auth (no RLS)
class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (Index("uq_users_email_lower", text("lower(email)"), unique=True),)


class UserSession(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = _created()
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user_agent: Mapped[str] = mapped_column(String(400), nullable=False, server_default="")
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")


class EmailVerificationToken(Base):
    __tablename__ = "email_verification_tokens"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    ip_address: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")
    created_at: Mapped[datetime] = _created()


# --------------------------------------------------------------------------- integrations (RLS)
class OAuthState(Base):
    __tablename__ = "oauth_states"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    state_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()


class OAuthConnection(Base):
    __tablename__ = "oauth_connections"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    provider: Mapped[str] = mapped_column(String(20), nullable=False)  # jira | google
    external_account_id: Mapped[str] = mapped_column(String(255), nullable=False)
    account_label: Mapped[str] = mapped_column(String(320), nullable=False, server_default="")
    scopes: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="active")
    access_token_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    refresh_token_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    __table_args__ = (
        UniqueConstraint("user_id", "provider", "external_account_id", name="uq_conn_user_provider_account"),
        UniqueConstraint("id", "user_id", name="uq_conn_id_user"),
    )


class DataSource(Base):
    __tablename__ = "data_sources"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    connection_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)  # jira | google_drive | local
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="idle")
    is_synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_source_id_user"),
        ForeignKeyConstraint(
            ["connection_id", "user_id"],
            ["oauth_connections.id", "oauth_connections.user_id"],
            ondelete="CASCADE",
            name="fk_source_connection_same_user",
        ),
    )


class SelectedResource(Base):
    __tablename__ = "selected_resources"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    resource_type: Mapped[str] = mapped_column(
        String(30), nullable=False
    )  # jira_project | drive_file | drive_folder
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("data_source_id", "resource_type", "external_id", name="uq_resource_per_source"),
        ForeignKeyConstraint(
            ["data_source_id", "user_id"],
            ["data_sources.id", "data_sources.user_id"],
            ondelete="CASCADE",
            name="fk_resource_source_same_user",
        ),
    )


class LocalFile(Base):
    """Uploaded JSON/CSV/Markdown files backing a ``local`` data source."""

    __tablename__ = "local_files"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("data_source_id", "filename", name="uq_local_file_name"),
        ForeignKeyConstraint(
            ["data_source_id", "user_id"],
            ["data_sources.id", "data_sources.user_id"],
            ondelete="CASCADE",
            name="fk_local_file_source_same_user",
        ),
    )


# --------------------------------------------------------------------------- graph (RLS)
class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    # NULL source = user-level shared entity (e.g. a Person resolved across sources).
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    external_id: Mapped[str] = mapped_column(String(500), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    source_url: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")
    resource_key: Mapped[str] = mapped_column(String(255), nullable=False, server_default="")
    last_sync_job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_entity_id_user"),
        ForeignKeyConstraint(
            ["source_id", "user_id"],
            ["data_sources.id", "data_sources.user_id"],
            ondelete="CASCADE",
            name="fk_entity_source_same_user",
        ),
        Index(
            "uq_entity_sourced",
            "user_id",
            "source_id",
            "external_id",
            unique=True,
            postgresql_where=text("source_id IS NOT NULL"),
        ),
        Index(
            "uq_entity_shared",
            "user_id",
            "entity_type",
            "external_id",
            unique=True,
            postgresql_where=text("source_id IS NULL"),
        ),
        Index("ix_entities_user_type", "user_id", "entity_type"),
        Index("ix_entities_source_resource", "user_id", "source_id", "resource_key"),
        Index(
            "ix_entities_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
    )


class EntityAlias(Base):
    __tablename__ = "entity_aliases"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    alias_type: Mapped[str] = mapped_column(String(40), nullable=False)  # email | name | jira_account | ...
    alias_value: Mapped[str] = mapped_column(String(500), nullable=False)
    __table_args__ = (
        UniqueConstraint("user_id", "alias_type", "alias_value", name="uq_alias_per_user"),
        ForeignKeyConstraint(
            ["entity_id", "user_id"],
            ["entities.id", "entities.user_id"],
            ondelete="CASCADE",
            name="fk_alias_entity_same_user",
        ),
    )


class Relationship(Base):
    __tablename__ = "relationships"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    from_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    to_entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    relation_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = _created()
    __table_args__ = (
        UniqueConstraint("from_entity_id", "to_entity_id", "relation_type", name="uq_relationship"),
        ForeignKeyConstraint(
            ["from_entity_id", "user_id"],
            ["entities.id", "entities.user_id"],
            ondelete="CASCADE",
            name="fk_rel_from_same_user",
        ),
        ForeignKeyConstraint(
            ["to_entity_id", "user_id"],
            ["entities.id", "entities.user_id"],
            ondelete="CASCADE",
            name="fk_rel_to_same_user",
        ),
        ForeignKeyConstraint(
            ["source_id", "user_id"],
            ["data_sources.id", "data_sources.user_id"],
            ondelete="CASCADE",
            name="fk_rel_source_same_user",
        ),
        CheckConstraint("from_entity_id <> to_entity_id", name="ck_rel_not_self"),
        Index("ix_rel_from", "user_id", "from_entity_id"),
        Index("ix_rel_to", "user_id", "to_entity_id"),
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # Dimension-less vector: the model/dimension is recorded per row in
    # embedding_model and queries always filter on it (spec §8 risk: model change).
    embedding = mapped_column(Vector(), nullable=True)
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, server_default="")
    tsv = mapped_column(TSVECTOR, Computed("to_tsvector('simple', content)", persisted=True))
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    __table_args__ = (
        UniqueConstraint("entity_id", "chunk_index", name="uq_chunk_position"),
        ForeignKeyConstraint(
            ["entity_id", "user_id"],
            ["entities.id", "entities.user_id"],
            ondelete="CASCADE",
            name="fk_chunk_entity_same_user",
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index("ix_chunks_user_model", "user_id", "embedding_model"),
        Index(
            "ix_chunks_content_trgm",
            "content",
            postgresql_using="gin",
            postgresql_ops={"content": "gin_trgm_ops"},
        ),
    )


# --------------------------------------------------------------------------- jobs & chat (RLS)
class SyncJob(Base):
    __tablename__ = "sync_jobs"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="queued")
    trigger: Mapped[str] = mapped_column(String(20), nullable=False, server_default="manual")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    worker_id: Mapped[str] = mapped_column(String(120), nullable=False, server_default="")
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    error: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    trace_id: Mapped[str] = mapped_column(String(32), nullable=False, server_default="")
    created_at: Mapped[datetime] = _created()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(
            ["data_source_id", "user_id"],
            ["data_sources.id", "data_sources.user_id"],
            ondelete="CASCADE",
            name="fk_job_source_same_user",
        ),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="ck_job_status"
        ),
        Index("ix_jobs_status_created", "status", "created_at"),
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = _owner()
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    citations: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default="[]")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    created_at: Mapped[datetime] = _created()
    __table_args__ = (Index("ix_chat_conversation", "user_id", "conversation_id", "created_at"),)


# --------------------------------------------------------------------------- telemetry (RLS)
class TraceRow(Base):
    __tablename__ = "traces"
    trace_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[uuid.UUID] = _owner()
    kind: Mapped[str] = mapped_column(String(30), nullable=False)  # chat | search | sync | oauth | ...
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    span_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    __table_args__ = (
        UniqueConstraint("trace_id", "user_id", name="uq_trace_id_user"),
        Index("ix_traces_user_started", "user_id", "started_at"),
        Index("ix_traces_user_kind", "user_id", "kind", "started_at"),
    )


class TraceSpanRow(Base):
    __tablename__ = "trace_spans"
    id: Mapped[uuid.UUID] = _uuid_pk()
    trace_id: Mapped[str] = mapped_column(String(32), nullable=False)
    user_id: Mapped[uuid.UUID] = _owner()
    span_id: Mapped[str] = mapped_column(String(16), nullable=False)
    parent_span_id: Mapped[str | None] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)
    error: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default="{}")
    events: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default="[]")
    __table_args__ = (
        UniqueConstraint("trace_id", "span_id", name="uq_span_per_trace"),
        ForeignKeyConstraint(
            ["trace_id", "user_id"],
            ["traces.trace_id", "traces.user_id"],
            ondelete="CASCADE",
            name="fk_span_trace_same_user",
        ),
        Index("ix_spans_trace", "trace_id", "started_at"),
    )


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
    "traces",
    "trace_spans",
    "local_files",
)
