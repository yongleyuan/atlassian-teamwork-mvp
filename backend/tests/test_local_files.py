"""Unit tests: local file parsing, ADF conversion, text helpers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.ingest import local_files as lf
from app.ingest.text import (
    adf_to_text,
    content_hash,
    find_drive_ids,
    find_issue_keys,
    normalize_name,
    normalize_whitespace,
)
from app.ingest.types import NormalizedRecord, PersonRef

SAMPLE = Path(__file__).resolve().parents[2] / "sample_data" / "northwind"


# --------------------------------------------------------------------------- people
@pytest.mark.parametrize(
    "value, expected",
    [
        ("alice@x.com", PersonRef("alice", "alice@x.com", "local")),
        ("Alice Chen", PersonRef("Alice Chen", None, "local")),
        ("Alice Chen <Alice@X.com>", PersonRef("Alice Chen", "alice@x.com", "local")),
        ({"name": "Bob", "email": "B@x.com"}, PersonRef("Bob", "b@x.com", "local")),
        ({"email": "c@x.com"}, PersonRef("c", "c@x.com", "local")),
        ({}, None),
        ("", None),
        (None, None),
    ],
)
def test_person_from(value, expected):
    assert lf.person_from(value) == expected


# --------------------------------------------------------------------------- JSON
def test_sample_json_parses_into_tc01_shape():
    result = lf.parse_json("northwind.json", (SAMPLE / "northwind.json").read_bytes())
    types = [r.entity_type for r in result.records]
    assert types.count("Project") == 3 and types.count("WorkItem") == 10
    assert result.errors == []
    assert len(result.stats["people"]) == 6
    app101 = next(r for r in result.records if r.external_id == "issue:APP-101")
    assert app101.attributes["status"] == "In Progress"
    assert ("issue_key", "APP-101") in app101.aliases
    rels = {(link.relation_type, link.target, link.reverse) for link in app101.links}
    assert ("BELONGS_TO", "APP", False) in rels
    assert ("BLOCKS", "APP-102", True) in rels  # blocked_by → reverse BLOCKS
    assert [(r, p.email) for r, p in app101.people] == [
        ("ASSIGNED_TO", "david.kim@northwind.example"),
        ("CREATED_BY", "alice.chen@northwind.example"),
    ]


def test_json_item_errors_do_not_abort_file():
    payload = {"work_items": [{"title": "no key"}, {"key": "OK-1", "title": "fine"}, "not-an-object"]}
    result = lf.parse_json("x.json", json.dumps(payload).encode())
    assert [r.external_id for r in result.records] == ["issue:OK-1"]
    assert [e.item for e in result.errors] == ["work_items[0]", "work_items[2]"]


def test_json_section_must_be_list():
    result = lf.parse_json("x.json", b'{"projects": {"key": "A"}}')
    assert result.records == [] and "must be a list" in result.errors[0].error


@pytest.mark.parametrize("data", [b"{not json", b"[1, 2]", b"\xff\xfe"])
def test_invalid_json_raises(data):
    with pytest.raises(lf.FileFormatError):
        lf.parse_json("x.json", data)


# --------------------------------------------------------------------------- CSV
def test_csv_work_items():
    data = (
        b"Key,Title,Status,Project,Assignee_Name,Assignee_Email,Blocks,Labels\n"
        b"ABC-1,First,To Do,ABC,Dana Lee,dana@x.com,ABC-2;ABC-3,a;b\n"
        b",missing key,,,,,,\n"
    )
    result = lf.parse_csv("items.csv", data)
    rec = result.records[0]
    assert rec.external_id == "issue:ABC-1" and rec.attributes["labels"] == ["a", "b"]
    assert rec.people[0][1] == PersonRef("Dana Lee", "dana@x.com", "local")
    assert {link.target for link in rec.links if link.relation_type == "BLOCKS"} == {"ABC-2", "ABC-3"}
    assert result.errors[0].item == "line 3"


def test_csv_requires_key_and_title():
    with pytest.raises(lf.FileFormatError, match="key"):
        lf.parse_csv("x.csv", b"name,value\na,b\n")


# --------------------------------------------------------------------------- Markdown
def test_frontmatter_parsing_lists_and_scalars():
    meta, body = lf.parse_frontmatter(
        "---\ntitle: 'Hello'\ntags: [a, b]\npeople:\n  - x@y.com\n  - z\n---\nBody"
    )
    assert meta == {"title": "Hello", "tags": ["a", "b"], "people": ["x@y.com", "z"]}
    assert body == "Body"


def test_markdown_without_frontmatter_uses_heading_and_filename():
    result = lf.parse_markdown("notes.md", b"# My Title\n\nMentions APP-7.")
    rec = result.records[0]
    assert rec.title == "My Title" and rec.external_id == "doc:notes"
    assert [(link.relation_type, link.target) for link in rec.links] == [("REFERENCES", "APP-7")]


def test_meeting_markdown_links_and_attendees():
    data = (SAMPLE / "apollo-weekly-sync-2026-11-20.md").read_bytes()
    rec = lf.parse_markdown("apollo-weekly-sync-2026-11-20.md", data).records[0]
    assert rec.entity_type == "Meeting"
    assert rec.attributes["date"] == "2026-11-20"
    recorded = {link.target for link in rec.links if link.relation_type == "RECORDED_IN"}
    assert {"APP-102", "APP-103", "APP-104", "ORI-203"} <= recorded
    assert all(link.reverse for link in rec.links if link.relation_type == "RECORDED_IN")
    assert len([p for r, p in rec.people if r == "RELATED_TO"]) == 4


def test_meeting_detected_from_title_when_type_missing():
    rec = lf.parse_markdown("x.md", b"# Sprint retro notes\n").records[0]
    assert rec.entity_type == "Meeting"


def test_document_author_with_angle_email():
    rec = lf.parse_markdown("api.md", (SAMPLE / "api-integration-plan.md").read_bytes()).records[0]
    assert rec.people == [("CREATED_BY", PersonRef("Alice Chen", "alice.chen@northwind.example", "local"))]


def test_parse_file_dispatch_and_unsupported():
    assert lf.parse_file("a.MD", b"# x").records[0].entity_type == "Document"
    with pytest.raises(lf.FileFormatError, match="unsupported"):
        lf.parse_file("a.exe", b"x")


# --------------------------------------------------------------------------- records
def test_record_validation():
    with pytest.raises(ValueError):
        NormalizedRecord(external_id="x", entity_type="Spaceship", title="t")
    with pytest.raises(ValueError):
        NormalizedRecord(external_id="", entity_type="Document", title="t")
    assert NormalizedRecord(external_id="x", entity_type="Document", title="").title == "x"


# --------------------------------------------------------------------------- text helpers
def test_adf_to_text():
    adf = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": "Hello "},
                    {"type": "mention", "attrs": {"text": "@Ann"}},
                ],
            },
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [{"type": "paragraph", "content": [{"type": "text", "text": "one"}]}],
                    }
                ],
            },
            {
                "type": "paragraph",
                "content": [
                    {
                        "type": "inlineCard",
                        "attrs": {
                            "url": "https://docs.google.com/document/d/abcdefghijklmnopqrstuvwxyz/edit"
                        },
                    }
                ],
            },
        ],
    }
    text = adf_to_text(adf)
    assert "Hello @Ann" in text and "- one" in text and "docs.google.com" in text
    assert adf_to_text(None) == "" and adf_to_text("plain") == "plain"


def test_issue_key_and_drive_id_extraction():
    text = "See APP-101, ORI-7 and abc-1; not A-1. Doc https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz/edit"
    assert find_issue_keys(text) == {"APP-101", "ORI-7"}
    assert find_drive_ids(text) == {"1AbCdEfGhIjKlMnOpQrStUvWxYz"}
    assert find_drive_ids("https://drive.google.com/open?id=1234567890abcdefghijXYZ") == {
        "1234567890abcdefghijXYZ"
    }


def test_normalize_name_and_whitespace():
    assert normalize_name("  José   ÁLVAREZ ") == "jose alvarez"
    assert normalize_whitespace("a  \t b\n\n\n\nc") == "a b\n\nc"


def test_content_hash_stable_and_sensitive():
    assert content_hash("a", {"x": 1, "y": 2}) == content_hash("a", {"y": 2, "x": 1})
    assert content_hash("a") != content_hash("b")
