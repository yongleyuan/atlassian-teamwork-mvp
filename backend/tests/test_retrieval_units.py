"""Unit tests: tokenizer, embeddings, chunking, headers, RRF fusion, snippets, query terms."""

from __future__ import annotations

import math
import uuid

import httpx
import pytest
import respx

from app.ai.embeddings import HashEmbedding, OpenAICompatibleEmbedding, get_embedder, tokenize
from app.config import Settings
from app.index.chunker import Neighbor, build_header, chunk_entity, split_text
from app.integrations.providers import ProviderError
from app.search.hybrid import make_snippet, query_terms, rrf_fuse


# --------------------------------------------------------------------------- embeddings
def test_tokenize_words_bigrams_cjk_and_ids():
    toks = tokenize("Integrate the payment API for APP-101 数据保留")
    assert "payment" in toks and "the" not in toks  # stop word removed
    assert "payment_api" in toks  # word bigram
    assert "app-101" in toks and "101" in toks  # id + its parts
    assert "数据" in toks and "保" in toks  # CJK bigram + unigram


def _cos(a, b):  # noqa: ANN001, ANN202
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedding_deterministic_normalised_and_similar():
    emb = HashEmbedding(256)
    a, b, c = emb.embed(
        ["payment gateway integration", "integrate the payment gateway", "offline mobile sync"]
    )
    assert emb.embed(["payment gateway integration"])[0] == a
    assert math.isclose(math.sqrt(sum(v * v for v in a)), 1.0, rel_tol=1e-9)
    assert _cos(a, b) > _cos(a, c)
    assert emb.model_id == "hash-v1-256" and len(a) == 256


def test_hash_embedding_empty_text_is_zero_vector():
    assert set(HashEmbedding(64).embed([""])[0]) == {0.0}


@respx.mock
def test_openai_compatible_embedding_batches_and_orders():
    route = respx.post("https://emb.example/v1/embeddings").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [{"index": 1, "embedding": [0.0, 1.0]}, {"index": 0, "embedding": [1.0, 0.0]}],
                "usage": {"total_tokens": 7},
            },
        )
    )
    emb = OpenAICompatibleEmbedding("https://emb.example/v1/", "key", "m")
    assert emb.embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]
    assert route.calls[0].request.headers["Authorization"] == "Bearer key"
    assert emb.model_id == "openai:m"


@respx.mock
def test_openai_embedding_errors():
    respx.post("https://emb.example/v1/embeddings").mock(return_value=httpx.Response(500))
    with pytest.raises(ProviderError):
        OpenAICompatibleEmbedding("https://emb.example/v1", "key", "m").embed(["a"])
    with pytest.raises(ProviderError):
        OpenAICompatibleEmbedding("https://emb.example/v1", "", "m")


def test_get_embedder_from_settings():
    assert get_embedder(Settings(_env_file=None, hash_embedding_dim=128)).model_id == "hash-v1-128"


# --------------------------------------------------------------------------- chunking
def test_split_text_short_and_long():
    assert split_text("", 100, 10) == []
    assert split_text("short", 100, 10) == ["short"]
    paras = "\n\n".join(f"Paragraph {i} " + "x" * 80 for i in range(10))
    chunks = split_text(paras, 300, 50)
    assert len(chunks) > 1 and all(len(c) <= 300 + 60 for c in chunks)
    assert "Paragraph 0" in chunks[0] and "Paragraph 9" in chunks[-1]


def test_split_text_hard_splits_giant_paragraph():
    chunks = split_text("y" * 1000, 300, 50)
    assert len(chunks) >= 4 and all(len(c) <= 300 for c in chunks)


def test_header_includes_attributes_and_relationships():
    header = build_header(
        "WorkItem",
        "Integrate payment gateway API",
        {"key": "APP-101", "status": "In Progress", "labels": ["a", "b"]},
        [
            Neighbor("ASSIGNED_TO", "out", "David Kim"),
            Neighbor("BLOCKS", "in", "Obtain vendor sandbox credentials", "APP-102"),
            Neighbor("BELONGS_TO", "out", "Project Apollo", "APP"),
            Neighbor("UNKNOWN", "out", "ignored"),
        ],
    )
    assert header.startswith("[WorkItem] Integrate payment gateway API | Key: APP-101 | Status: In Progress")
    assert "Labels: a, b" in header and "Assignee: David Kim" in header
    assert "Blocked by: APP-102 Obtain vendor sandbox credentials" in header
    assert "Part of: APP Project Apollo" in header and "ignored" not in header


def test_chunk_entity_prefixes_every_chunk_with_header():
    chunks = chunk_entity("Document", "Plan", "\n\n".join("p" * 150 for _ in range(10)), {}, [], 400, 50)
    assert len(chunks) > 1 and all(c.startswith("[Document] Plan") for c in chunks)
    assert chunk_entity("Person", "Ann", "", {}, [], 400, 50) == ["[Person] Ann"]


# --------------------------------------------------------------------------- fusion
def test_rrf_rewards_agreement_and_keeps_best_chunk_per_entity():
    e1, e2, e3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    c1a, c1b, c2, c3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    fused = rrf_fuse(
        {
            "keyword": [(c2, e2, "two"), (c1a, e1, "one-a")],
            "vector": [(c1a, e1, "one-a"), (c3, e3, "three"), (c1b, e1, "one-b")],
        },
        rrf_k=60,
    )
    assert set(fused) == {e1, e2, e3}
    assert fused[e1].chunk_id == c1a  # appears in both channels → best chunk
    assert fused[e1].channels == {"keyword": 2, "vector": 1}
    assert fused[e1].score > fused[e2].score > fused[e3].score


def test_snippet_centres_on_query_term_and_skips_header():
    text = "[WorkItem] T | Status: x\n\n" + "a " * 300 + "PayBridge decision here " + "b " * 300
    snip = make_snippet(text, "why PayBridge")
    assert "PayBridge" in snip and "[WorkItem]" not in snip and snip.startswith("…")


def test_query_terms_strip_stopwords_and_unsafe_chars():
    assert query_terms("What is blocking APP-101's 'payment'?") == ["blocking", "app-101", "payment"]
    assert query_terms("the of and") == []
