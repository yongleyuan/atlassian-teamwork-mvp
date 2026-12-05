"""Turn an entity (plus its graph context) into indexable text chunks (spec §5.6 steps 2–3).

Each chunk starts with a compact *header* describing the entity and its most
useful relationships ("Assignee: David Kim | Blocked by: APP-102 …"). That is
what lets plain full-text and vector search answer questions such as "who is
working on the payment integration?" — the answer lives in the graph, and the
header puts it next to the text.
"""

from __future__ import annotations

from dataclasses import dataclass

# (relation, direction) → header label. direction "out": entity → other; "in": other → entity.
HEADER_LABELS: dict[tuple[str, str], str] = {
    ("ASSIGNED_TO", "out"): "Assignee",
    ("CREATED_BY", "out"): "Created by",
    ("OWNED_BY", "out"): "Owner",
    ("BELONGS_TO", "out"): "Part of",
    ("BLOCKS", "out"): "Blocks",
    ("BLOCKS", "in"): "Blocked by",
    ("REFERENCES", "out"): "References",
    ("REFERENCES", "in"): "Referenced by",
    ("RECORDED_IN", "out"): "Discussed in",
    ("RECORDED_IN", "in"): "Discusses",
    ("RELATED_TO", "out"): "Related",
    ("RELATED_TO", "in"): "Related",
    ("MENTIONS", "out"): "Mentions",
    ("MENTIONS", "in"): "Mentioned in",
    ("ASSIGNED_TO", "in"): "Assigned work",
    ("OWNED_BY", "in"): "Owns",
    ("CREATED_BY", "in"): "Created",
    ("BELONGS_TO", "in"): "Contains",
}
ATTRIBUTE_LABELS = (
    ("key", "Key"),
    ("status", "Status"),
    ("priority", "Priority"),
    ("type", "Type"),
    ("due_date", "Due"),
    ("date", "Date"),
    ("labels", "Labels"),
    ("folder", "Folder"),
    ("emails", "E-mail"),
)
MAX_PER_LABEL = 12


@dataclass(frozen=True)
class Neighbor:
    relation: str
    direction: str  # "out" | "in"
    title: str
    key: str | None = None
    entity_type: str = ""

    def label_text(self) -> str:
        return f"{self.key} {self.title}" if self.key and self.key not in self.title else self.title


def build_header(entity_type: str, title: str, attributes: dict, neighbors: list[Neighbor]) -> str:
    parts = [f"[{entity_type}] {title}"]
    for attr, label in ATTRIBUTE_LABELS:
        value = attributes.get(attr)
        if value:
            parts.append(f"{label}: {', '.join(map(str, value)) if isinstance(value, list) else value}")
    grouped: dict[str, list[str]] = {}
    for n in neighbors:
        label = HEADER_LABELS.get((n.relation, n.direction))
        if label:
            grouped.setdefault(label, [])
            text = n.label_text()
            if text not in grouped[label] and len(grouped[label]) < MAX_PER_LABEL:
                grouped[label].append(text)
    for label, items in grouped.items():
        parts.append(f"{label}: {'; '.join(items)}")
    return " | ".join(parts)


def split_text(text: str, size: int, overlap: int) -> list[str]:
    """Paragraph-aware splitting into ≈``size``-char chunks with ``overlap`` chars of context."""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= size:
        return [text]
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        while len(para) > size:  # hard-split very long paragraphs
            head, para = para[:size], para[size - overlap :]
            if current:
                chunks.append(current)
                current = ""
            chunks.append(head)
        candidate = f"{current}\n\n{para}" if current else para
        if len(candidate) <= size:
            current = candidate
        else:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            current = f"{tail}\n\n{para}".strip() if tail else para
    if current:
        chunks.append(current)
    return chunks


def chunk_entity(
    entity_type: str,
    title: str,
    content: str,
    attributes: dict,
    neighbors: list[Neighbor],
    size: int,
    overlap: int,
) -> list[str]:
    header = build_header(entity_type, title, attributes, neighbors)
    bodies = split_text(content, max(200, size - len(header) - 2), overlap)
    if not bodies:
        return [header]
    return [f"{header}\n\n{body}" for body in bodies]
