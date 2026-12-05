"""Database engine and session helpers.

Two kinds of sessions exist:

* :func:`system_session` — no user context. Only for auth bootstrap tables
  (users, sessions, e-mail tokens, audit events) which have no Row-Level
  Security. Queries against user-data tables return **zero rows** here,
  because RLS policies require ``app.current_user_id``.
* :func:`user_session` — sets ``app.current_user_id`` at the start of every
  transaction (including transactions opened after a commit), so PostgreSQL
  Row-Level Security filters every query to the signed-in user (spec §10.3:
  defense in depth on top of explicit ``user_id`` filters in application code).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

USER_CONTEXT_KEY = "rls_user_id"


@lru_cache
def get_engine(url: str | None = None) -> Engine:
    url = url or get_settings().database_url
    return create_engine(url, pool_pre_ping=True, pool_size=10, max_overflow=10, future=True)


def _session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@event.listens_for(Session, "after_begin")
def _apply_rls_context(session: Session, transaction, connection) -> None:  # noqa: ANN001
    """Re-apply the RLS user id whenever a new transaction begins."""
    user_id = session.info.get(USER_CONTEXT_KEY)
    if user_id is not None:
        connection.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"), {"uid": str(user_id)}
        )


def make_session(engine: Engine | None = None, user_id: uuid.UUID | None = None) -> Session:
    session = _session_factory(engine or get_engine())()
    if user_id is not None:
        session.info[USER_CONTEXT_KEY] = user_id
    return session


@contextmanager
def system_session(engine: Engine | None = None) -> Iterator[Session]:
    session = make_session(engine)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def user_session(user_id: uuid.UUID, engine: Engine | None = None) -> Iterator[Session]:
    session = make_session(engine, user_id=user_id)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_database(engine: Engine | None = None) -> bool:
    try:
        with (engine or get_engine()).connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
