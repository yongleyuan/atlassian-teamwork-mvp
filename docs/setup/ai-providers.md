# AI providers (LLM and embeddings)

The app works **fully offline by default**. AI keys are optional upgrades.

| Setting | Default | Options |
|---------|---------|---------|
| `LLM_PROVIDER` | `extractive` | `extractive` · `openai` · `anthropic` |
| `EMBEDDING_PROVIDER` | `hash` | `hash` · `openai` |

## Offline defaults

- **`extractive`** answers by quoting the evidence sentences that best match the question, each
  with its `[S#]` citation. Answers are labelled *offline extractive mode*. When nothing matches
  well enough, it reports insufficient evidence instead of guessing.
- **`hash`** embeddings (`hash-v1-512`) are deterministic feature-hashing vectors. Together with
  full-text search they reach Recall@5 = 0.975 on the bundled evaluation set.

## Claude (Anthropic)

```dotenv
LLM_PROVIDER=anthropic
LLM_API_KEY=sk-ant-...          # or leave empty and set ANTHROPIC_API_KEY
LLM_MODEL=                      # default: claude-opus-5-5
LLM_EFFORT=medium               # low | medium | high | xhigh | max
```

1. Create a key at <https://platform.claude.com/> → API keys.
2. Put it in `.env` (never commit it) and restart the API.

How it is called (`backend/app/ai/llm_anthropic.py`, official `anthropic` SDK):

- `claude-opus-5-5` with `output_config.effort` (Opus 5.5 always uses adaptive thinking;
  effort controls depth and cost — `low` is cheaper and usually fine for short Q&A).
- **Refusal fallback enabled**: `fallbacks="default"` with beta `server-side-fallback-2026-07-01`.
  If a safety classifier declines, the API retries on a suitable fallback model within the same
  call. If the whole chain declines, the app shows "insufficient evidence".
- The static system prompt is marked for **prompt caching**.
- SDK retries 429/5xx twice; other errors become a 502 with a safe message, and the chat trace
  shows `status=error`.

## Any OpenAI-compatible endpoint

```dotenv
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.openai.com/v1     # or Azure OpenAI, vLLM, Ollama (http://host:11434/v1), …
LLM_API_KEY=...
LLM_MODEL=<model name>

EMBEDDING_PROVIDER=openai
EMBEDDING_BASE_URL=https://api.openai.com/v1
EMBEDDING_API_KEY=...
EMBEDDING_MODEL=text-embedding-3-small
```

Switching the embedding provider/model is safe: vectors are stored with their model id and the next
sync re-indexes everything that lacks vectors for the new model (ADR-003). Until that sync runs,
vector search returns nothing and keyword search keeps working.

## What leaves your server

Only for non-offline providers: the question, up to 8 evidence excerpts (≤ 1,800 characters each)
and relationship facts from **your own** data. No tokens, e-mails beyond what appears in the
evidence, or other users' data are sent. The provider's data-retention terms apply.
