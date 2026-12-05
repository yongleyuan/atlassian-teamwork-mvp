"""Migration and schema integrity tests (spec §5.3)."""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text

from app.models import RLS_TABLES, Base


def _ignorable(diff) -> bool:  # noqa: ANN001
    # Index expression/op-class details are not reflected identically; ignore index-only noise.
    kind = diff[0] if isinstance(diff, tuple) else diff[0][0]
    return kind in {"add_index", "remove_index"}


def test_models_match_migrated_schema(admin_engine):
    with admin_engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": False})
        diffs = [d for d in compare_metadata(ctx, Base.metadata) if not _ignorable(d)]
    assert diffs == [], f"ORM models drifted from migrations: {diffs}"


def test_extensions_installed(admin_engine):
    with admin_engine.connect() as conn:
        exts = set(conn.execute(text("SELECT extname FROM pg_extension")).scalars())
    assert {"vector", "pg_trgm"} <= exts


def test_rls_enabled_on_every_user_data_table(admin_engine):
    with admin_engine.connect() as conn:
        rows = dict(
            conn.execute(
                text("SELECT relname, relrowsecurity FROM pg_class WHERE relname = ANY(:t)"),
                {"t": list(RLS_TABLES)},
            ).all()
        )
    assert set(rows) == set(RLS_TABLES)
    assert all(rows.values()), f"RLS disabled on: {[t for t, on in rows.items() if not on]}"


def test_every_rls_table_has_not_null_user_id(admin_engine):
    with admin_engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT table_name, is_nullable FROM information_schema.columns "
                "WHERE column_name='user_id' AND table_name = ANY(:t)"
            ),
            {"t": list(RLS_TABLES)},
        ).all()
    assert {r[0] for r in rows} == set(RLS_TABLES)
    assert all(r[1] == "NO" for r in rows)


def test_app_role_is_not_superuser_and_cannot_bypass_rls(admin_engine):
    with admin_engine.connect() as conn:
        row = conn.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname='teamwork_app'")
        ).one()
    assert row == (False, False)


def test_app_role_cannot_touch_alembic_version(app_engine):
    import pytest
    from sqlalchemy.exc import ProgrammingError

    with pytest.raises(ProgrammingError), app_engine.connect() as conn:
        conn.execute(text("SELECT * FROM alembic_version"))
