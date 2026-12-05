"""CLI: evaluate retrieval for one account that has imported ``sample_data/northwind``.

    python -m app.evaluation.run_eval --email you@example.com [--json report.json]

Uses ``DATABASE_URL`` and the configured embedding provider. The run is traced
(kind ``evaluation``) and visible in that user's trace list.
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import func, select

from app.ai.embeddings import get_embedder
from app.config import get_settings
from app.db import get_engine, system_session, user_session
from app.evaluation.retrieval import evaluate, format_report
from app.models import User
from app.telemetry.store import DatabaseSink
from app.telemetry.tracing import set_sink


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--json", help="write the full report to this file")
    args = parser.parse_args(argv)

    settings = get_settings()
    engine = get_engine(settings.database_url)
    set_sink(DatabaseSink(engine))
    with system_session(engine) as db:
        user_id = db.scalar(select(User.id).where(func.lower(User.email) == args.email.lower()))
    if user_id is None:
        print(f"No user {args.email}", file=sys.stderr)
        return 2
    with user_session(user_id, engine) as db:
        report = evaluate(
            db,
            user_id,
            get_embedder(settings),
            keyword_k=settings.retrieval_keyword_k,
            vector_k=settings.retrieval_vector_k,
            rrf_k=settings.rrf_k,
        )
    print(format_report(report))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, ensure_ascii=False, default=str)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
