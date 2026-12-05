"""Claude provider using the official ``anthropic`` Python SDK.

Defaults (override with env): model ``claude-opus-5-5`` (``LLM_MODEL``),
effort ``medium`` (``LLM_EFFORT``). Opus 5.5 always thinks adaptively, so no
``thinking`` parameter is sent; ``output_config.effort`` controls depth.

* **Refusal fallback** is enabled server-side (``fallbacks="default"``, beta
  ``server-side-fallback-2026-07-01``): if a safety classifier declines, the
  API retries on a suitable fallback model inside the same call.
* **Prompt caching**: the static system prompt carries ``cache_control`` so
  repeated questions reuse it.
* The SDK retries 408/409/429/5xx and connection errors (``max_retries=2``);
  everything left over is mapped to :class:`ProviderError` with a safe message.

Credentials: ``LLM_API_KEY`` if set, otherwise the SDK's normal resolution
(``ANTHROPIC_API_KEY`` …). The key is never logged.
"""

from __future__ import annotations

import logging

import anthropic

from app.ai.llm import LLMResult
from app.config import Settings
from app.integrations.providers import ProviderError

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_TOKENS = 16000  # non-streaming default; answers are short, but never truncate mid-thought


class AnthropicLLM:
    name = "anthropic"

    def __init__(
        self, client: anthropic.Anthropic, model: str = DEFAULT_MODEL, effort: str = "medium"
    ) -> None:
        self.client, self.model, self.effort = client, model, effort

    @classmethod
    def from_settings(cls, settings: Settings) -> AnthropicLLM:
        client = anthropic.Anthropic(
            api_key=settings.llm_api_key or None,
            timeout=settings.llm_timeout_seconds,
            max_retries=2,
        )
        return cls(client, settings.llm_model or DEFAULT_MODEL, settings.llm_effort)

    def generate(self, system: str, user: str) -> LLMResult:
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                betas=[FALLBACK_BETA],
                fallbacks="default",
                output_config={"effort": self.effort},
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.AuthenticationError as exc:
            raise ProviderError("Anthropic rejected the API key") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ProviderError("Anthropic API key lacks permission for this model") from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(f"Unknown Anthropic model '{self.model}'") from exc
        except anthropic.BadRequestError as exc:
            raise ProviderError(f"Anthropic rejected the request (400): {exc.message[:200]}") from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Anthropic rate limit reached; try again shortly") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic API error ({exc.status_code})") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError("Anthropic API unreachable") from exc

        stop = response.stop_reason or ""
        text = "".join(block.text for block in response.content if block.type == "text")
        usage = response.usage
        extra = {
            "request_id": getattr(response, "_request_id", None),
            "served_by": response.model,
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
        }
        if stop == "refusal":
            # Whole fallback chain declined: surface as "no answer", never as content.
            details = getattr(response, "stop_details", None)
            extra["refusal_category"] = getattr(details, "category", None) if details else None
            text = ""
        elif stop == "max_tokens":
            extra["truncated"] = True
        return LLMResult(
            text=text,
            provider=self.name,
            model=response.model,
            input_tokens=usage.input_tokens or 0,
            output_tokens=usage.output_tokens or 0,
            stop_reason=stop,
            extra=extra,
        )
