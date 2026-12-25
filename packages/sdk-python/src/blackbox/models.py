"""Journaled chat completions over an ordered list of OpenAI-compatible providers."""

import copy
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, TypeVar

import httpx

from blackbox_engine.executor import Executor, PolicyDenied
from blackbox_engine.recovery import ToolSpec

T = TypeVar("T")

MAX_INVALID = 2  # answers of one provider before trying the next

# The name that policies use. The executor never calls fn: complete() sends the requests.
SPEC = ToolSpec("model", lambda args, key: None, "read")


class ModelsExhausted(Exception):
    """Every provider failed. Recorded, so a replay raises it again without asking them."""


@dataclass(frozen=True)
class ModelProvider:
    """An OpenAI-compatible endpoint. `timeout` limits each network wait, in seconds."""

    name: str
    base_url: str
    model: str
    api_key: str | None = field(default=None, repr=False)
    usd_per_1m_input: Decimal = Decimal(0)
    usd_per_1m_output: Decimal = Decimal(0)
    timeout: float = 30


def complete(
    executor: Executor,
    position: int,
    providers: list[ModelProvider],
    messages: list[dict],
    validate: Callable[[dict], T],
) -> T:
    if not providers:
        raise ValueError("at least one provider is required")
    # Only the messages identify the call, so a restart may bring other providers.
    call = executor.open(SPEC, {"messages": messages}, position)
    if "model_committed" in call.recorded:
        return validate(copy.deepcopy(call.recorded["model_committed"]["response"]))
    if "call_failed" in call.recorded:
        raise ModelsExhausted(call.recorded["call_failed"]["error"])
    if "call_denied" in call.recorded:
        raise PolicyDenied(call.recorded["call_denied"]["reason"])
    executor.authorize(call)

    failures = []
    for provider in providers:
        for _ in range(MAX_INVALID):
            began = time.monotonic()
            text, reason = _request(provider, messages)
            facts = {
                "provider": provider.name,
                "model": provider.model,
                "latency_ms": round((time.monotonic() - began) * 1000),
                **_usage(provider, text),
            }
            if text is not None:
                try:
                    answer = json.loads(json.loads(text)["choices"][0]["message"]["content"])
                    if not isinstance(answer, dict):
                        raise TypeError("expected a JSON object")
                    json.dumps(answer, allow_nan=False)  # or it could not be stored
                    value = validate(copy.deepcopy(answer))
                except Exception as error:
                    reason = f"invalid answer: {type(error).__name__}: {error}"
                else:
                    executor.record(call, "model_committed", response=answer, **facts)
                    return value
            executor.record(call, "model_fallback", reason=reason, **facts)
            if text is None:
                break
        failures.append(f"{provider.name}: {reason}")
    executor.record(call, "call_failed", error="; ".join(failures))
    raise ModelsExhausted(call.recorded["call_failed"]["error"])


def _request(provider: ModelProvider, messages: list[dict]) -> tuple[str | None, str | None]:
    """The body of a successful response, or None and why there is none."""
    headers = {"Authorization": f"Bearer {provider.api_key}"} if provider.api_key else {}
    try:
        response = httpx.post(
            f"{provider.base_url.rstrip('/')}/chat/completions",
            headers=headers,
            json={
                "model": provider.model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                "temperature": 0,
            },
            timeout=provider.timeout,
        )
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        return None, type(error).__name__  # its text can hold the key, from a header or the URL
    if not response.is_success:
        return None, f"HTTP {response.status_code}"
    text = response.text
    # A shorter key is a placeholder such as "ollama", which an answer may contain by chance.
    if provider.api_key and len(provider.api_key) >= 8:
        text = text.replace(provider.api_key, "[REDACTED]")
    return text, None


def _usage(provider: ModelProvider, text: str | None) -> dict[str, Any]:
    """Tokens, None if the provider did not report them, and what they cost."""
    try:
        usage = json.loads(text)["usage"]
        counts = [usage["prompt_tokens"], usage["completion_tokens"]]
        if not all(isinstance(count, int) and count >= 0 for count in counts):
            raise ValueError("invalid usage")
    except Exception:
        return {"input_tokens": None, "output_tokens": None, "cost_usd": "0"}
    prices = (provider.usd_per_1m_input, provider.usd_per_1m_output)
    cost = sum(n * Decimal(str(price)) for n, price in zip(counts, prices)) / 1_000_000
    return {"input_tokens": counts[0], "output_tokens": counts[1], "cost_usd": f"{cost:f}"}
