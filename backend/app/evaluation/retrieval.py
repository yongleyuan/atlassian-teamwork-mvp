"""Retrieval quality evaluation: Recall@k over a labelled question set (spec §6.2).

Recall@k for one question = |relevant ∩ top-k| / |relevant|; the report's
headline number is the mean over all questions. Each run is also traced
(kind ``evaluation``) so individual misses can be inspected step by step.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import EmbeddingProvider
from app.models import Entity
from app.search.hybrid import hybrid_search
from app.telemetry.tracing import start_trace

DATASET = Path(__file__).with_name("dataset.json")


@dataclass
class QuestionResult:
    id: str
    question: str
    recall: float
    relevant: list[str]
    retrieved: list[str]
    missing: list[str]


def load_dataset(path: Path = DATASET) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_ref(db: Session, ref: dict) -> uuid.UUID | None:
    stmt = select(Entity.id)
    if "key" in ref:
        stmt = stmt.where(Entity.attributes["key"].astext == ref["key"])
    if "title" in ref:
        stmt = stmt.where(Entity.title == ref["title"])
    if "type" in ref:
        stmt = stmt.where(Entity.entity_type == ref["type"])
    return db.scalars(stmt.limit(1)).first()


def evaluate(
    db: Session, user_id: uuid.UUID, embedder: EmbeddingProvider, dataset: dict | None = None, **search_kw
) -> dict:
    dataset = dataset or load_dataset()
    k = dataset.get("k", 5)
    titles = dict(db.execute(select(Entity.id, Entity.title)).all())
    results: list[QuestionResult] = []
    with start_trace(
        "evaluation", name="evaluation.retrieval", user_id=user_id, questions=len(dataset["questions"])
    ) as tr:
        for q in dataset["questions"]:
            relevant = {rid for rid in (resolve_ref(db, r) for r in q["relevant"]) if rid}
            hits = hybrid_search(db, user_id, q["question"], embedder, limit=k, **search_kw)
            top = [h.entity_id for h in hits[:k]]
            found = relevant & set(top)
            recall = len(found) / len(q["relevant"]) if q["relevant"] else 1.0
            results.append(
                QuestionResult(
                    id=q["id"],
                    question=q["question"],
                    recall=recall,
                    relevant=[titles.get(r, str(r)) for r in relevant],
                    retrieved=[titles.get(t, str(t)) for t in top],
                    missing=[titles.get(r, str(r)) for r in relevant - found]
                    + ["<unresolved ref>"] * (len(q["relevant"]) - len(relevant)),
                )
            )
        mean = sum(r.recall for r in results) / len(results)
        tr.set(mean_recall=round(mean, 4), k=k, misses=[r.id for r in results if r.recall < 1])
    return {
        "k": k,
        "mean_recall": mean,
        "target": dataset.get("target_recall", 0.8),
        "passed": mean >= dataset.get("target_recall", 0.8),
        "embedding_model": embedder.model_id,
        "trace_id": tr.trace_id,
        "questions": [r.__dict__ for r in results],
    }


def format_report(report: dict) -> str:
    lines = [
        f"Recall@{report['k']} = {report['mean_recall']:.3f} (target ≥ {report['target']:.2f}) "
        f"{'PASS' if report['passed'] else 'FAIL'} · embeddings: {report['embedding_model']}",
        "",
    ]
    for q in report["questions"]:
        mark = "✓" if q["recall"] == 1 else ("~" if q["recall"] > 0 else "✗")
        lines.append(f"{mark} {q['id']} {q['recall']:.2f}  {q['question']}")
        if q["missing"]:
            lines.append(f"      missing: {', '.join(q['missing'])} | got: {', '.join(q['retrieved'])}")
    return "\n".join(lines)
