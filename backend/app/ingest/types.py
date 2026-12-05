"""Source-independent records produced by connectors (spec §5.2 Normalizer).

Connectors (Jira, Drive, local files) translate provider payloads into these
dataclasses. Everything downstream — identity resolution, relationship
building, indexing — only ever sees this shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

ENTITY_TYPES = ("Person", "Project", "WorkItem", "Document", "Meeting")
RELATION_TYPES = (
    "BELONGS_TO",
    "ASSIGNED_TO",
    "OWNED_BY",
    "CREATED_BY",
    "REFERENCES",
    "MENTIONS",
    "BLOCKS",
    "RELATED_TO",
    "RECORDED_IN",
)


@dataclass(frozen=True)
class PersonRef:
    """A human as seen by one source. At least one identifier must be present."""

    display_name: str = ""
    email: str | None = None
    account_type: str | None = None  # e.g. "jira_account", "google_user", "local"
    account_id: str | None = None

    def is_empty(self) -> bool:
        return not (self.display_name.strip() or self.email or self.account_id)


@dataclass(frozen=True)
class LinkRef:
    """A directed edge from the record to another entity.

    ``target`` is resolved by alias first (``alias_type``/``target``), e.g.
    ``("issue_key", "APP-101")`` or ``("drive_file", "1AbC")``; with
    ``alias_type=None`` it is an external id within the same source.
    """

    relation_type: str
    target: str
    alias_type: str | None = None
    reverse: bool = False  # True: edge points from target to this record
    provenance: dict[str, Any] = field(default_factory=dict)


@dataclass
class NormalizedRecord:
    external_id: str
    entity_type: str
    title: str
    content: str = ""
    source_url: str = ""
    resource_key: str = ""  # which selected resource produced it (project key, drive id, file name)
    attributes: dict[str, Any] = field(default_factory=dict)
    aliases: list[tuple[str, str]] = field(default_factory=list)  # (alias_type, value)
    people: list[tuple[str, PersonRef]] = field(default_factory=list)  # (relation_type, person)
    links: list[LinkRef] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.entity_type not in ENTITY_TYPES:
            raise ValueError(f"unknown entity type {self.entity_type!r}")
        if not self.external_id:
            raise ValueError("external_id is required")
        self.title = (self.title or self.external_id).strip()[:1000]
        for rel, _ in self.people:
            if rel not in RELATION_TYPES:
                raise ValueError(f"unknown relation type {rel!r}")
        for link in self.links:
            if link.relation_type not in RELATION_TYPES:
                raise ValueError(f"unknown relation type {link.relation_type!r}")


@dataclass
class ItemError:
    resource: str
    item: str
    error: str

    def as_dict(self) -> dict[str, str]:
        return {"resource": self.resource, "item": self.item, "error": self.error[:300]}


@dataclass
class FetchResult:
    """What a connector returns for one sync run."""

    records: list[NormalizedRecord] = field(default_factory=list)
    errors: list[ItemError] = field(default_factory=list)
    complete_resources: set[str] = field(default_factory=set)  # safe to mirror-delete within
    stats: dict[str, Any] = field(default_factory=dict)
