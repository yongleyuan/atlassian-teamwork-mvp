"""Text helpers: Atlassian Document Format → text, mention extraction, hashing."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

# Jira issue keys: project key (letter, then letters/digits/_) + "-" + number.
ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9_]{1,9}-[1-9][0-9]{0,6})\b")
# Google Drive / Docs URLs carry the file id after /d/ or ?id=
DRIVE_URL_RE = re.compile(
    r"https://(?:docs|drive)\.google\.com/[^\s)\]>\"']*?(?:/d/|[?&]id=)([A-Za-z0-9_-]{20,})"
)

_BLOCK_NODES = {"paragraph", "heading", "blockquote", "listItem", "codeBlock", "rule", "tableRow", "panel"}


def adf_to_text(node: Any) -> str:
    """Flatten Atlassian Document Format (Jira Cloud rich text) to plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_to_text(n) for n in node)
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    if kind == "text":
        return node.get("text", "")
    if kind == "hardBreak":
        return "\n"
    if kind == "mention":
        return node.get("attrs", {}).get("text", "")
    if kind in {"inlineCard", "blockCard", "embedCard"}:
        return " " + node.get("attrs", {}).get("url", "") + " "
    if kind == "emoji":
        return node.get("attrs", {}).get("text", "")
    inner = adf_to_text(node.get("content", []))
    if kind == "listItem":
        return "- " + inner.strip() + "\n"
    if kind == "tableCell" or kind == "tableHeader":
        return inner.strip() + " | "
    if kind in _BLOCK_NODES:
        return inner.rstrip() + "\n"
    return inner


def normalize_whitespace(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def normalize_name(name: str) -> str:
    """Key for name-based identity matching: case/accents/spacing-insensitive."""
    decomposed = unicodedata.normalize("NFKD", name or "")
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", stripped).strip().casefold()


def find_issue_keys(text: str) -> set[str]:
    return set(ISSUE_KEY_RE.findall(text or ""))


def find_drive_ids(text: str) -> set[str]:
    return set(DRIVE_URL_RE.findall(text or ""))


def content_hash(*parts: Any) -> str:
    payload = json.dumps(parts, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()
