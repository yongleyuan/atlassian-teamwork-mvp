# UAT — Part 09: AI assistant with cited answers

**Scope:** `POST /api/chat`: grounded answers, citation validation, refusal on missing evidence,
conversation history, provider configuration, isolation, per-step traces.
**Spec:** §4.2 (AI Q&A with source title/type/URL/snippet), §4.3 (read-only), §5.5, §5.6 online
steps 1–8, §6.2 (citations from this round only; ≥ 90% supported; refusal on no-answer; LLM P95 < 15 s),
§6.3 TC-05, TC-06, TC-07, §7 demo steps 5–7.
**Providers:** [docs/setup/ai-providers.md](../setup/ai-providers.md). Criteria hold for every provider;
run them once with `extractive` (offline) and once with your configured LLM.

## Criteria

| ID | Priority | Given / When / Then |
|----|----------|---------------------|
| UAT-09-01 | Must | **Given** the Northwind data, **when** I ask "What is blocking the payment gateway integration in Project Apollo?", **then** the answer names the vendor sandbox credentials / Legal DPA and cites them (TC-05). |
| UAT-09-02 | Must | **Given** any answer, **then** every `[S#]` in the text has a citation card with title, type, source, link/file and snippet, and each card opens the cited entity. |
| UAT-09-03 | Must | **Given** a question the data cannot answer ("recipe for chocolate cake"), **then** the assistant says it could not find enough evidence and shows no citations (TC-07). |
| UAT-09-04 | Must | **Given** the model returns a citation id that was not in the evidence, **then** it is removed; if no valid citation remains, the answer is treated as insufficient evidence. |
| UAT-09-05 | Must | **Given** user B, **when** B asks about A's data, **then** B gets "insufficient evidence", and A's content never appears in B's prompt (TC-06, demo step 7). |
| UAT-09-06 | Must | **Given** answers from synthetic data, **then** their citations are marked synthetic. |
| UAT-09-07 | Must | **Given** an answer, **then** its `trace_id` shows `chat.analyze → chat.retrieve (search.*) → chat.graph_expand → chat.assemble (evidence list) → chat.generate (tokens, stop reason) → chat.validate_citations (valid/invalid ids)`. |
| UAT-09-08 | Must | **Given** the LLM provider is down or the key is wrong, **then** I get a clear error (502), nothing is invented, and the trace shows the failure. |
| UAT-09-09 | Must | **Given** `LLM_PROVIDER=anthropic` with a key, **then** answers come from `claude-opus-5-5` (shown as model) and still cite only provided evidence. |
| UAT-09-10 | Should | **Given** a follow-up question in the same conversation, **then** earlier turns are provided as context and the conversation is listed with its messages. |
| UAT-09-11 | Should | **Given** 20 sample questions with an LLM provider, **then** ≥ 90% of cited key statements are supported by the cited source (manual review sheet: question, answer, each claim → supported Y/N). |
| UAT-09-12 | Should | **Given** an LLM provider, **then** chat P95 latency < 15 s (`span_duration_seconds{name="chat.answer"}`). |
| UAT-09-13 | Should | **Given** more than `CHAT_RATE_LIMIT_PER_MINUTE` questions per minute, **then** I get 429. |
