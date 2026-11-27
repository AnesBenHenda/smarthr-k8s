"""LLM provider factory (FR-14, G6): Ollama on the host or OpenRouter ``:free`` models,
plus a scripted fake for tests and the demo.

Messages use the OpenAI chat format internally:
  {"role": "system"|"user", "content": str}
  {"role": "assistant", "content": str, "tool_calls": [{"id", "type", "function": {...}}]}
  {"role": "tool", "tool_call_id": str, "name": str, "content": str}

This is the only module that sends POST requests, and only to the LLM endpoint.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from agent.config import LLMConfig

OPENROUTER_URL = "https://openrouter.ai/api/v1"
OPENROUTER_KEY_ENV = "OPENROUTER_API_KEY"  # noqa: S105 (env var name, not a secret)


class LLMError(RuntimeError):
    """The LLM could not answer (unreachable, rate limited, bad response)."""


class LLMBudgetExceededError(LLMError):
    """The daily request cap is used up (FR-4)."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""

    def as_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)},
                }
                for tc in self.tool_calls
            ]
        return msg


class LLM(Protocol):
    provider: str
    model: str

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse: ...


def _parse_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {"_raw": raw}
        return parsed if isinstance(parsed, dict) else {"_raw": raw}
    return {}


class OllamaLLM:
    provider = "ollama"

    def __init__(self, cfg: LLMConfig, client: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self.model = cfg.model
        self._client = client or httpx.AsyncClient(base_url=cfg.base_url, timeout=cfg.timeout_s)

    @staticmethod
    def _to_ollama(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                out.append(
                    {
                        "role": "assistant",
                        "content": m.get("content", ""),
                        "tool_calls": [
                            {
                                "function": {
                                    "name": tc["function"]["name"],
                                    "arguments": _parse_args(tc["function"]["arguments"]),
                                }
                            }
                            for tc in m["tool_calls"]
                        ],
                    }
                )
            elif m["role"] == "tool":
                out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name")})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        return out

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": self._to_ollama(messages),
            "stream": False,
            "keep_alive": self.cfg.keep_alive,
            "think": self.cfg.think,
            "options": {"temperature": self.cfg.temperature},
        }
        if tools:
            body["tools"] = tools
        try:
            resp = await self._client.post("/api/chat", json=body)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(f"ollama request failed: {type(exc).__name__}") from exc
        msg = data.get("message") or {}
        calls = [
            ToolCall(
                id=f"call_{i}",
                name=tc.get("function", {}).get("name", ""),
                arguments=_parse_args(tc.get("function", {}).get("arguments")),
            )
            for i, tc in enumerate(msg.get("tool_calls") or [])
        ]
        return LLMResponse(
            content=msg.get("content") or "",
            tool_calls=calls,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
            model=self.model,
        )


RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class OpenRouterLLM:
    provider = "openrouter"
    # Free models often return 429/5xx from the upstream provider. Retry with backoff
    # (PRD §14); every attempt counts against the free daily request quota.
    retry_delays_s: tuple[float, ...] = (3.0, 8.0)

    def __init__(
        self,
        cfg: LLMConfig,
        client: httpx.AsyncClient | None = None,
        api_key: str | None = None,
    ) -> None:
        key = api_key or os.environ.get(OPENROUTER_KEY_ENV)
        if not key:
            raise LLMError(f"{OPENROUTER_KEY_ENV} is not set (env or *.local.env)")
        self.cfg = cfg
        self.model = cfg.model
        base = cfg.base_url if "openrouter" in cfg.base_url else OPENROUTER_URL
        self._client = client or httpx.AsyncClient(
            base_url=base,
            timeout=cfg.timeout_s,
            headers={"Authorization": f"Bearer {key}", "X-Title": "smarthr-incident-agent"},
        )

    async def _post_with_retry(self, body: dict[str, Any]) -> httpx.Response:
        for delay in (*self.retry_delays_s, None):
            resp = await self._client.post("/chat/completions", json=body)
            if resp.status_code not in RETRY_STATUS or delay is None:
                resp.raise_for_status()
                return resp
            await asyncio.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.cfg.temperature,
        }
        if self.cfg.fallback_models:
            # OpenRouter model routing: tried in order on rate limits / outages (FR-17).
            body["models"] = [self.model, *self.cfg.fallback_models]
        if tools:
            body["tools"] = tools
        try:
            resp = await self._post_with_retry(body)
            data = resp.json()
            if "error" in data and "choices" not in data:
                raise LLMError(f"openrouter error: {str(data['error'].get('message'))[:120]}")
            msg = data["choices"][0]["message"]
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            raise LLMError(f"openrouter request failed: {type(exc).__name__}") from exc
        usage = data.get("usage") or {}
        return LLMResponse(
            content=msg.get("content") or "",
            tool_calls=[
                ToolCall(
                    id=tc.get("id") or f"call_{i}",
                    name=tc["function"]["name"],
                    arguments=_parse_args(tc["function"].get("arguments")),
                )
                for i, tc in enumerate(msg.get("tool_calls") or [])
            ],
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            model=data.get("model") or self.model,
        )


Script = Sequence[LLMResponse] | Callable[[list[dict[str, Any]]], LLMResponse]


class FakeLLM:
    """Scripted LLM for tests and ``make demo``. Records every message list it sees so
    tests can assert what would have been sent to a real provider."""

    provider = "fake"

    def __init__(
        self, script: Script, model: str = "fake-llm", delay_s: float = 0.0, fail: bool = False
    ) -> None:
        self.model = model
        self._script = script
        self._step = 0
        self.delay_s = delay_s
        self.fail = fail
        self.seen: list[list[dict[str, Any]]] = []

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        self.seen.append(json.loads(json.dumps(messages)))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.fail:
            raise LLMError("fake LLM configured to fail")
        if callable(self._script):
            return self._script(messages)
        if self._step >= len(self._script):
            raise LLMError("fake LLM script exhausted")
        resp = self._script[self._step]
        self._step += 1
        return resp


class DisabledLLM:
    """provider "none": every request fails, so reports fall back to the raw alert."""

    provider = "none"
    model = "none"

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        raise LLMError("LLM disabled (llm.provider: none)")


class BudgetedLLM:
    """Wraps a provider with a per-UTC-day request cap (0 = unlimited)."""

    def __init__(self, inner: LLM, daily_cap: int, today: Callable[[], str] | None = None) -> None:
        self.inner = inner
        self.provider = inner.provider
        self.model = inner.model
        self.daily_cap = daily_cap
        self._today = today or (lambda: datetime.now(UTC).date().isoformat())
        self._day = self._today()
        self.used = 0

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        day = self._today()
        if day != self._day:
            self._day, self.used = day, 0
        if self.daily_cap and self.used >= self.daily_cap:
            raise LLMBudgetExceededError(f"daily LLM request cap {self.daily_cap} reached")
        self.used += 1
        return await self.inner.chat(messages, tools)


def build_llm(cfg: LLMConfig, *, script: Script | None = None) -> LLM:
    inner: LLM
    if cfg.provider == "ollama":
        inner = OllamaLLM(cfg)
    elif cfg.provider == "openrouter":
        inner = OpenRouterLLM(cfg)
    elif cfg.provider == "none":
        inner = DisabledLLM()
    else:
        if script is None:
            raise LLMError("provider 'fake' needs a script (tests and make demo only)")
        inner = FakeLLM(script)
    return BudgetedLLM(inner, cfg.daily_request_cap)
