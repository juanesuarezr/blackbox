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
    """An OpenAI-compatible endpoint.

    `timeout`, in seconds, limits each network wait and is also the deadline to receive the
    whole answer. The deadline is checked when data arrives, so a stall just before it can take
    up to twice as long. Response headers that arrive byte by byte are not covered.

    `headers` go with every request. Put the secret in `api_key`: only that one is redacted.
    """

    name: str
    base_url: str
    model: str
    api_key: str | None = field(default=None, repr=False)
    usd_per_1m_input: Decimal = Decimal(0)
    usd_per_1m_output: Decimal = Decimal(0)
    timeout: float = 30
    headers: dict[str, str] = field(default_factory=dict, repr=False, hash=False)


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
                    answer = _storable(answer, provider.api_key)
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
    headers = dict(provider.headers)
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    deadline = time.monotonic() + provider.timeout
    body = bytearray()
    try:
        with httpx.stream(
            "POST",
            f"{provider.base_url.rstrip('/')}/chat/completions",
            headers=headers,
            json={
                "model": provider.model,
                "messages": messages,
                "response_format": {"type": "json_object"},
                "temperature": 0,
            },
            timeout=provider.timeout,
        ) as response:
            if not response.is_success:
                return None, f"HTTP {response.status_code}"
            for chunk in response.iter_bytes():
                body += chunk
                if time.monotonic() > deadline:
                    return None, "timeout"
    # A header that is not ASCII, such as a mistyped key, is a UnicodeEncodeError.
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeEncodeError) as error:
        return None, type(error).__name__  # its text can hold the key, from a header or the URL
    return body.decode(response.encoding or "utf-8", errors="replace"), None


def _storable(answer: dict, api_key: str | None) -> dict:
    """The answer without the key, if the provider echoed it. ValueError if it is not JSON."""
    text = json.dumps(answer, allow_nan=False)
    key = (api_key or "").strip()
    # A shorter key is a placeholder such as "ollama", which an answer may contain by chance.
    if len(key) >= 8:
        text = text.replace(json.dumps(key)[1:-1], "[REDACTED]")
    return json.loads(text)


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
