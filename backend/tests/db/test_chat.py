"""AI assistant end-to-end (spec §5.5 /api/chat, §5.6, §6.2 citation & refusal targets, TC-05/06/07)."""

from __future__ import annotations

import uuid

import pytest

from app.ai.llm import LLMResult
from app.integrations.providers import ProviderError
from tests.db.conftest import signup_and_login
from tests.db.test_ingestion import drain, import_sample


@pytest.fixture
def loaded(client):
    me = signup_and_login(client, f"{uuid.uuid4().hex[:6]}@example.com")
    client.user_id = uuid.UUID(me["id"])
    import_sample(client)
    drain(client)
    return client


def ask(client, question: str, **extra) -> dict:  # noqa: ANN001, ANN003
    r = client.post("/api/chat", json={"question": question, **extra})
    assert r.status_code == 200, r.text
    return r.json()


class ScriptedLLM:
    """Returns a fixed answer; records the prompt it received."""

    name, model = "scripted", "scripted-1"

    def __init__(self, text: str) -> None:
        self.text, self.prompts = text, []

    def generate(self, system: str, user: str) -> LLMResult:
        self.prompts.append(user)
        return LLMResult(
            self.text, self.name, self.model, input_tokens=10, output_tokens=3, stop_reason="end_turn"
        )


# --------------------------------------------------------------------------- TC-05 / TC-07
def test_tc05_blockers_answer_cites_evidence(loaded):
    data = ask(loaded, "What is blocking the payment gateway integration in Project Apollo?")
    assert data["insufficient_evidence"] is False
    assert data["citations"], data
    cited_titles = {c["title"] for c in data["citations"]}
    assert cited_titles & {"Obtain vendor sandbox credentials", "Integrate payment gateway API"}
    for c in data["citations"]:
        assert f"[{c['id']}]" in data["answer"]
        assert c["is_synthetic"] is True  # synthetic data stays labelled in answers
        detail = loaded.get(f"/api/entities/{c['entity_id']}")
        assert detail.status_code == 200  # every citation opens its entity (demo step 6)
    assert data["provider"] == "extractive" and data["trace_id"]


def test_tc07_unanswerable_question_is_refused(loaded):
    data = ask(loaded, "What is the recipe for chocolate cake?")
    assert data["insufficient_evidence"] is True and data["citations"] == []
    assert "could not find enough evidence" in data["answer"]


def test_no_data_means_no_llm_call(client):
    signup_and_login(client, "empty@example.com")
    llm = ScriptedLLM("should not be called [S1]")
    client.app.state.llm = llm
    data = ask(client, "Anything at all?")
    assert data["insufficient_evidence"] is True and llm.prompts == []


# --------------------------------------------------------------------------- citation validation
def test_invented_citation_ids_are_removed(loaded):
    loaded.app.state.llm = ScriptedLLM("Legal approval is pending [S1][S42].")
    data = ask(loaded, "Has Legal approved the vendor DPA?")
    assert "[S42]" not in data["answer"] and "[S1]" in data["answer"]
    assert [c["id"] for c in data["citations"]] == ["S1"]


def test_answer_with_only_invalid_citations_is_insufficient(loaded):
    loaded.app.state.llm = ScriptedLLM("Totally made up fact [S99].")
    data = ask(loaded, "Has Legal approved the vendor DPA?")
    assert data["insufficient_evidence"] is True and data["citations"] == []


def test_model_insufficient_sentinel_respected(loaded):
    loaded.app.state.llm = ScriptedLLM("INSUFFICIENT_EVIDENCE")
    assert ask(loaded, "Who won the 1998 World Cup?")["insufficient_evidence"] is True


def test_prompt_contains_graph_facts_and_named_entities(loaded):
    llm = ScriptedLLM("ok [S1]")
    loaded.app.state.llm = llm
    ask(loaded, "What does APP-101 depend on?")
    prompt = llm.prompts[0]
    assert "Graph facts" in prompt and "BLOCKS" in prompt
    assert "Integrate payment gateway API" in prompt  # key-named entity pulled into evidence


# --------------------------------------------------------------------------- isolation
def test_tc06_other_user_gets_nothing_from_my_data(loaded, client_factory):
    other = client_factory()
    signup_and_login(other, "curious@example.com")
    llm = ScriptedLLM("leak? [S1]")
    other.app.state.llm = llm
    data = ask(other, "What is blocking the payment gateway integration?")
    assert data["insufficient_evidence"] is True and data["citations"] == []
    assert llm.prompts == []  # nothing of user A was ever placed in a prompt


# --------------------------------------------------------------------------- telemetry & history
def test_chat_trace_records_every_step(loaded):
    data = ask(loaded, "Who leads Project Apollo?")
    detail = loaded.get(f"/api/telemetry/traces/{data['trace_id']}").json()
    names = [s["name"] for s in detail["spans"]]
    for step in (
        "chat.answer",
        "chat.analyze",
        "chat.retrieve",
        "search.keyword",
        "search.vector",
        "search.fuse",
        "chat.graph_expand",
        "chat.assemble",
        "chat.generate",
        "chat.validate_citations",
    ):
        assert step in names, step
    assemble = next(s for s in detail["spans"] if s["name"] == "chat.assemble")
    assert assemble["attributes"]["evidence"][0]["sid"] == "S1"
    validate = next(s for s in detail["spans"] if s["name"] == "chat.validate_citations")
    assert validate["attributes"]["insufficient_evidence"] is False


def test_conversation_history_persisted_and_listed(loaded):
    first = ask(loaded, "Who leads Project Apollo?")
    cid = first["conversation_id"]
    llm = ScriptedLLM("ok [S1]")
    loaded.app.state.llm = llm
    ask(loaded, "And what is their latest decision?", conversation_id=cid)
    assert "Who leads Project Apollo?" in llm.prompts[0]  # history provided as context
    convs = loaded.get("/api/chat/conversations").json()["conversations"]
    assert convs[0]["id"] == cid and convs[0]["messages"] == 4
    msgs = loaded.get(f"/api/chat/conversations/{cid}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[1]["trace_id"] == first["trace_id"] and msgs[1]["citations"]


def test_conversation_of_other_user_not_visible(loaded, client_factory):
    cid = ask(loaded, "Who leads Project Apollo?")["conversation_id"]
    other = client_factory()
    signup_and_login(other, "c2@example.com")
    assert other.get(f"/api/chat/conversations/{cid}").status_code == 404


# --------------------------------------------------------------------------- failures & limits
def test_provider_error_returns_502_and_failed_trace(loaded):
    class Broken:
        name, model = "broken", "x"

        def generate(self, system, user):  # noqa: ANN001, ANN201
            raise ProviderError("upstream down")

    loaded.app.state.llm = Broken()
    r = loaded.post("/api/chat", json={"question": "Who leads Project Apollo?"})
    assert r.status_code == 502 and "upstream down" in r.json()["detail"]
    traces = loaded.get("/api/telemetry/traces", params={"kind": "chat", "status": "error"}).json()["traces"]
    assert traces and "upstream down" in traces[0]["error"]


def test_chat_rate_limit(client_factory):
    c = client_factory(chat_rate_limit_per_minute=2)
    signup_and_login(c, "chatty@example.com")
    codes = [c.post("/api/chat", json={"question": "hi"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_chat_requires_login_and_csrf(client):
    assert client.post("/api/chat", json={"question": "x"}).status_code == 401
    signup_and_login(client, "csrf-chat@example.com")
    del client.headers["X-CSRF-Token"]
    assert client.post("/api/chat", json={"question": "x"}).status_code == 403
