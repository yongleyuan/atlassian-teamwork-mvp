"""Embedding providers (spec §5.1: abstract provider interface).

* :class:`HashEmbedding` — offline, deterministic feature hashing of word
  unigrams/bigrams and CJK character bigrams. No network, no key; good enough
  for lexical-semantic overlap and for tests. Model id ``hash-v1-<dim>``.
* :class:`OpenAICompatibleEmbedding` — any server implementing
  ``POST {base}/embeddings`` (OpenAI, Azure OpenAI, vLLM, Ollama's OpenAI API…).

Every vector row stores the model id, and queries filter on it (ADR-003), so
switching providers never mixes incompatible vectors.
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol

import httpx

from app.config import Settings
from app.integrations.providers import ProviderError
from app.telemetry import metrics
from app.telemetry.tracing import span

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]*|[À-ɏ]+", re.UNICODE)
_CJK = re.compile(r"[㐀-䶿一-鿿぀-ヿ가-힯]")
STOP_WORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were will with "
    "what who which when where how why does do did can could should would i we you they he she our your".split()
)


class EmbeddingProvider(Protocol):
    model_id: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    words = [w for w in _WORD.findall(lowered) if w not in STOP_WORDS]
    cjk = [c for c in lowered if _CJK.match(c)]
    tokens = list(words)
    tokens += [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
    tokens += cjk + [a + b for a, b in zip(cjk, cjk[1:], strict=False)]
    # Split hyphenated ids too ("app-101" → "app", "101") so partial matches still overlap.
    tokens += [part for w in words if "-" in w for part in w.split("-") if part]
    return tokens


class HashEmbedding:
    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.model_id = f"hash-v1-{dim}"

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        counts: dict[str, int] = {}
        for tok in tokenize(text):
            counts[tok] = counts.get(tok, 0) + 1
        for tok, n in counts.items():
            digest = hashlib.blake2b(tok.encode(), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[idx] += sign * (1.0 + math.log(n))  # sublinear tf
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


class OpenAICompatibleEmbedding:
    BATCH = 64

    def __init__(self, base_url: str, api_key: str, model: str, http: httpx.Client | None = None) -> None:
        if not api_key:
            raise ProviderError("EMBEDDING_API_KEY is required for the openai embedding provider")
        self.url = base_url.rstrip("/") + "/embeddings"
        self.api_key, self.model = api_key, model
        self.model_id = f"openai:{model}"
        self.http = http or httpx.Client(timeout=60.0)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self.BATCH):
            batch = texts[i : i + self.BATCH]
            with span("embedding.request", provider="openai", model=self.model, inputs=len(batch)) as sp:
                try:
                    resp = self.http.post(
                        self.url,
                        json={"model": self.model, "input": batch},
                        headers={"Authorization": f"Bearer {self.api_key}"},
                    )
                except httpx.HTTPError as exc:
                    raise ProviderError(f"embedding endpoint unreachable: {type(exc).__name__}") from exc
                if resp.status_code >= 400:
                    raise ProviderError(f"embedding endpoint returned {resp.status_code}")
                data = resp.json()
                vectors = [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
                tokens = (data.get("usage") or {}).get("total_tokens", 0)
                metrics.LLM_TOKENS.labels("openai-embedding", "input").inc(tokens)
                sp.set(total_tokens=tokens, dim=len(vectors[0]) if vectors else 0)
            out.extend(vectors)
        return out


@lru_cache(maxsize=4)
def _cached(provider: str, dim: int, base: str, key: str, model: str) -> EmbeddingProvider:
    if provider == "openai":
        return OpenAICompatibleEmbedding(base, key, model)
    return HashEmbedding(dim)


def get_embedder(settings: Settings) -> EmbeddingProvider:
    return _cached(
        settings.embedding_provider,
        settings.hash_embedding_dim,
        settings.embedding_base_url,
        settings.embedding_api_key,
        settings.embedding_model,
    )
