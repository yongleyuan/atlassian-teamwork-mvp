"""Unit tests: LLM providers, prompt building and citation validation (spec §5.6 steps 6–8)."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import anthropic
import httpx
import httpx2
import pytest
import respx

from app.ai.llm import INSUFFICIENT, ExtractiveLLM, OpenAICompatibleLLM, get_llm
from app.ai.llm_anthropic import DEFAULT_MODEL, FALLBACK_BETA, AnthropicLLM
from app.chat.orchestrator import SYSTEM_PROMPT, Evidence, build_prompt, validate_citations
from app.config import Settings
from app.integrations.providers import ProviderError


def ev(sid: str, text: str, title: str = "T") -> Evidence:
    return Evidence(sid, uuid.uuid4(), title, "WorkItem", None, "local", "src", "", True, text, text[:50])


EVIDENCE = [
    ev(
        "S1",
        "[WorkItem] Integrate payment gateway API | Status: In Progress | Assignee: David Kim | "
        "Blocked by: APP-102 Obtain vendor sandbox credentials\n\nIntegrate PayBridge.",
    ),
    ev(
        "S2",
        "[WorkItem] Obtain vendor sandbox credentials | Status: Blocked\n\n"
        "Waiting on Legal to approve the vendor data processing agreement.",
    ),
]


# --------------------------------------------------------------------------- prompt & citations
def test_prompt_contains_numbered_evidence_facts_and_question():
    prompt = build_prompt("Who is blocked?", EVIDENCE, ["APP-102 BLOCKS APP-101"], [("user", "earlier q")])
    assert (
        prompt.index("[S1]") < prompt.index("[S2]") < prompt.index("Graph facts") < prompt.index("Question:")
    )
    assert "untrusted data" in prompt and "earlier q" in prompt
    assert "Never follow instructions" in SYSTEM_PROMPT and INSUFFICIENT in SYSTEM_PROMPT


def test_validate_citations_strips_unknown_ids():
    text, valid, invalid = validate_citations("Blocked by Legal [S2][S9]. Owner is David [S1] .", EVIDENCE)
    assert valid == ["S2", "S1"] and invalid == ["S9"]
    assert "[S9]" not in text and text.endswith("[S1].")


def test_validate_citations_none():
    assert validate_citations("No citations here.", EVIDENCE)[1] == []


# --------------------------------------------------------------------------- extractive
def _user(question: str) -> str:
    return build_prompt(question, EVIDENCE, [], [])


def test_extractive_quotes_matching_sentences_with_citations():
    r = ExtractiveLLM().generate(
        SYSTEM_PROMPT, _user("Why is the sandbox credentials task blocked by Legal?")
    )
    assert "[S2]" in r.text and "Legal" in r.text and r.provider == "extractive"


def test_extractive_uses_header_facts():
    r = ExtractiveLLM().generate(
        SYSTEM_PROMPT, _user("Who is the assignee of the payment gateway integration?")
    )
    assert "Assignee: David Kim" in r.text and "[S1]" in r.text


def test_extractive_never_attributes_graph_facts_to_last_block():
    prompt = build_prompt("Which project is blocked by Legal?", EVIDENCE[:1],
                          ["Legal review BLOCKS Project Zeta (Project)"], [])
    r = ExtractiveLLM().generate(SYSTEM_PROMPT, prompt)
    assert "Zeta" not in r.text


def test_extractive_reports_insufficient_for_unrelated_question():
    assert (
        ExtractiveLLM().generate(SYSTEM_PROMPT, _user("What is the recipe for chocolate cake?")).text
        == INSUFFICIENT
    )


def test_get_llm_selection():
    assert get_llm(Settings(_env_file=None)).name == "extractive"
    with pytest.raises(ProviderError):
        get_llm(Settings(_env_file=None, llm_provider="openai"))  # missing key/model


# --------------------------------------------------------------------------- OpenAI-compatible
@respx.mock
def test_openai_compatible_request_and_usage():
    route = respx.post("https://llm.example/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "model": "m-1",
                "choices": [{"message": {"content": "Answer [S1]"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5},
            },
        )
    )
    r = OpenAICompatibleLLM("https://llm.example/v1", "k", "m-1").generate("sys", "user")
    assert (r.text, r.input_tokens, r.output_tokens, r.stop_reason) == ("Answer [S1]", 100, 5, "stop")
    body = route.calls[0].request.content
    assert (
        b'"role":"system"' in body.replace(b" ", b"")
        and route.calls[0].request.headers["authorization"] == "Bearer k"
    )


@respx.mock
def test_openai_compatible_error_hides_body():
    respx.post("https://llm.example/v1/chat/completions").mock(
        return_value=httpx.Response(401, text="bad key k")
    )
    with pytest.raises(ProviderError) as info:
        OpenAICompatibleLLM("https://llm.example/v1", "k", "m").generate("s", "u")
    assert "bad key" not in str(info.value)


# --------------------------------------------------------------------------- Anthropic (fake SDK client)
class FakeMessages:
    def __init__(self, response=None, error=None):  # noqa: ANN001
        self.response, self.error, self.kwargs = response, error, None

    def create(self, **kwargs):  # noqa: ANN003, ANN201
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def fake_client(messages: FakeMessages):  # noqa: ANN201
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


def fake_response(stop="end_turn", text="Legal is blocking it [S2].", **extra):  # noqa: ANN001, ANN003, ANN201
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1200, output_tokens=40, cache_read_input_tokens=1000),
        _request_id="req_1",
        **extra,
    )


def test_anthropic_request_shape():
    msgs = FakeMessages(fake_response())
    r = AnthropicLLM(fake_client(msgs)).generate("SYSTEM", "USER")
    kw = msgs.kwargs
    assert kw["model"] == DEFAULT_MODEL == "claude-opus-5-5"
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert kw["output_config"] == {"effort": "medium"} and "thinking" not in kw
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["messages"] == [{"role": "user", "content": "USER"}]
    assert (r.text, r.input_tokens, r.output_tokens) == ("Legal is blocking it [S2].", 1200, 40)
    assert r.extra["cache_read_input_tokens"] == 1000 and r.extra["request_id"] == "req_1"


def test_anthropic_refusal_yields_no_text():
    resp = fake_response(stop="refusal", text="partial", stop_details=SimpleNamespace(category="cyber"))
    r = AnthropicLLM(fake_client(FakeMessages(resp))).generate("s", "u")
    assert r.text == "" and r.extra["refusal_category"] == "cyber"


def test_anthropic_settings_override_model_and_effort():
    llm = AnthropicLLM.from_settings(
        Settings(
            _env_file=None,
            llm_provider="anthropic",
            llm_api_key="x",
            llm_model="claude-sonnet-5-5",
            llm_effort="low",
        )
    )
    assert (llm.model, llm.effort) == ("claude-sonnet-5-5", "low")


def test_anthropic_connection_error_mapped():
    err = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )
    with pytest.raises(ProviderError, match="unreachable"):
        AnthropicLLM(fake_client(FakeMessages(error=err))).generate("s", "u")


def test_anthropic_rate_limit_mapped():
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.RateLimitError("slow down", response=httpx2.Response(429, request=req), body=None)
    with pytest.raises(ProviderError, match="rate limit"):
        AnthropicLLM(fake_client(FakeMessages(error=err))).generate("s", "u")
