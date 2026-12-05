"""LLM providers behind one small interface (spec §5.1 "abstract provider interface").

* ``extractive`` — offline, no key: picks the evidence sentences that best
  match the question and cites them. Deterministic; used by tests, demos and
  any deployment without an LLM contract. Says INSUFFICIENT_EVIDENCE when no
  sentence matches enough of the question.
* ``openai``     — any OpenAI-compatible ``/chat/completions`` endpoint (spec default).
* ``anthropic``  — Claude via the official SDK (see ``app.ai.llm_anthropic``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from app.config import Settings
from app.integrations.providers import ProviderError

INSUFFICIENT = "INSUFFICIENT_EVIDENCE"


@dataclass
class LLMResult:
    text: str
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str = ""
    extra: dict = field(default_factory=dict)


class LLMProvider(Protocol):
    name: str
    model: str

    def generate(self, system: str, user: str) -> LLMResult: ...


# --------------------------------------------------------------------------- extractive (offline)
_SENTENCE = re.compile(r"(?<=[.!?。！？])\s+|\n+|\s\|\s")
_TERM = re.compile(r"[0-9a-zÀ-ɏ][\w-]*", re.IGNORECASE)
_EVIDENCE = re.compile(r"^\[(S\d+)\][^\n]*\n(.*?)(?=^\[S\d+\]|\Z)", re.DOTALL | re.MULTILINE)
_STOP = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were will with what who "
    "which when where how why does do did can could should would i we you they our your about any there their".split()
)


def _stem(word: str) -> str:
    return word.lower()[:5]


def _terms(text: str) -> set[str]:
    return {_stem(w) for w in _TERM.findall(text) if w.lower() not in _STOP and len(w) > 1}


class ExtractiveLLM:
    """Answer by quoting the best-matching evidence sentences with their citation ids."""

    name = "extractive"
    model = "extractive-v1"
    MAX_SENTENCES = 4

    def generate(self, system: str, user: str) -> LLMResult:
        question = user.rsplit("Question:", 1)[-1].strip()
        q_terms = _terms(question)
        needed = max(1, math.ceil(len(q_terms) * 0.34))
        candidates: list[tuple[int, int, int, str, str]] = []  # (overlap, -rank, -len, sid, sentence)
        best_block = 0
        # Only numbered evidence is citable: cut off graph facts and the question before parsing blocks.
        evidence_part = re.split(r"\n(?:Graph facts|Question:)", user, maxsplit=1)[0]
        for rank, (sid, body) in enumerate(_EVIDENCE.findall(evidence_part)):
            sentences = [s.strip(" -•*#>\t") for s in _SENTENCE.split(body)]
            scored = [(len(q_terms & _terms(s)), s) for s in sentences if len(s) >= 8]
            block_score = max((o for o, _ in scored), default=0)
            best_block = max(best_block, block_score)
            if block_score < needed:
                continue  # block not relevant enough to quote from
            for overlap, sentence in scored:
                # "[Type] Title" header segments count for relevance but are never quoted.
                if overlap and not sentence.startswith("["):
                    candidates.append((overlap, -rank, -len(sentence), sid, sentence))
        if best_block < needed or not candidates:
            return LLMResult(INSUFFICIENT, self.name, self.model, stop_reason="end_turn")
        candidates.sort(reverse=True)
        picked, seen = [], set()
        for *_, sid, sentence in candidates:
            if sentence in seen:
                continue
            seen.add(sentence)
            picked.append(f"- {sentence.rstrip('.')}. [{sid}]")
            if len(picked) >= self.MAX_SENTENCES:
                break
        text = "Most relevant evidence (offline extractive mode):\n" + "\n".join(picked)
        return LLMResult(text, self.name, self.model, stop_reason="end_turn")


# --------------------------------------------------------------------------- OpenAI-compatible
class OpenAICompatibleLLM:
    name = "openai"

    def __init__(
        self, base_url: str, api_key: str, model: str, timeout: float = 60.0, http: httpx.Client | None = None
    ) -> None:
        if not api_key or not model:
            raise ProviderError("LLM_API_KEY and LLM_MODEL are required for the openai provider")
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key, self.model = api_key, model
        self.http = http or httpx.Client(timeout=timeout)

    def generate(self, system: str, user: str) -> LLMResult:
        try:
            resp = self.http.post(
                self.url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "temperature": 0.1,
                },
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"LLM endpoint unreachable: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            raise ProviderError(f"LLM endpoint returned {resp.status_code}")
        data = resp.json()
        choice = data["choices"][0]
        usage = data.get("usage") or {}
        return LLMResult(
            text=choice["message"].get("content") or "",
            provider=self.name,
            model=data.get("model", self.model),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            stop_reason=choice.get("finish_reason", ""),
        )


def get_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "openai":
        return OpenAICompatibleLLM(
            settings.llm_base_url, settings.llm_api_key, settings.llm_model, settings.llm_timeout_seconds
        )
    if settings.llm_provider == "anthropic":
        from app.ai.llm_anthropic import AnthropicLLM

        return AnthropicLLM.from_settings(settings)
    return ExtractiveLLM()
