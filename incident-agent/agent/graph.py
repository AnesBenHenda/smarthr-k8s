"""LangGraph investigation loop: agent (LLM) <-> tools, with a hard tool-call budget (FR-7).

When the budget is spent the model gets one last request without tools and is told to
write the report from the evidence it already has.
"""

from __future__ import annotations

import time
from typing import Any, TypedDict

from langgraph.graph import END, StateGraph

from agent.llm import LLM, LLMError, _parse_args
from agent.metrics import AgentMetrics
from agent.redaction import redact_obj
from agent.tools import ToolProvider
from agent.tracing import Tracer

FINALIZE_PROMPT = (
    "Tool budget exhausted. Do not call tools. Write the final JSON report now from the "
    "tool outputs above. If they are not enough, say so and use confidence low."
)


class AgentState(TypedDict):
    messages: list[dict[str, Any]]
    tool_calls_used: int
    final: str | None
    stop_reason: str | None
    prompt_tokens: int
    completion_tokens: int
    llm_requests: int


def initial_state(messages: list[dict[str, Any]]) -> AgentState:
    return AgentState(
        messages=messages,
        tool_calls_used=0,
        final=None,
        stop_reason=None,
        prompt_tokens=0,
        completion_tokens=0,
        llm_requests=0,
    )


def recursion_limit(max_tool_calls: int) -> int:
    # Each round is two graph steps (agent + tools); +2 rounds for the final answer.
    return 2 * (max_tool_calls + 2) + 2


def wrap_tool_output(name: str, output: str) -> str:
    """Mark tool output as untrusted data (SEC-6)."""
    return f'<tool_output tool="{name}" trust="untrusted">\n{output}\n</tool_output>'


def build_graph(
    llm: LLM,
    toolbox: ToolProvider,
    *,
    max_tool_calls: int,
    tracer: Tracer,
    metrics: AgentMetrics,
) -> Any:
    async def call_model(state: AgentState) -> dict[str, Any]:
        budget_left = max_tool_calls - state["tool_calls_used"]
        messages = list(state["messages"])
        tools = toolbox.schemas() if budget_left > 0 else []
        if budget_left <= 0:
            messages.append({"role": "user", "content": FINALIZE_PROMPT})
        t0 = time.monotonic()
        try:
            resp = await llm.chat(messages, tools)
        except LLMError as exc:
            metrics.llm_requests.labels(llm.provider, "error").inc()
            tracer.event("llm", outcome="error", error=str(exc))
            raise
        latency = time.monotonic() - t0
        metrics.llm_requests.labels(llm.provider, "ok").inc()
        metrics.llm_tokens.labels("prompt").inc(resp.prompt_tokens)
        metrics.llm_tokens.labels("completion").inc(resp.completion_tokens)
        tracer.event(
            "llm",
            outcome="ok",
            model=resp.model or llm.model,
            latency_s=round(latency, 3),
            prompt_tokens=resp.prompt_tokens,
            completion_tokens=resp.completion_tokens,
            tool_calls=[tc.name for tc in resp.tool_calls],
        )
        messages.append(resp.as_message())
        update: dict[str, Any] = {
            "messages": messages,
            "prompt_tokens": state["prompt_tokens"] + resp.prompt_tokens,
            "completion_tokens": state["completion_tokens"] + resp.completion_tokens,
            "llm_requests": state["llm_requests"] + 1,
        }
        if resp.tool_calls and budget_left > 0:
            update["final"] = None
        else:
            update["final"] = resp.content
            update["stop_reason"] = "tool_limit" if budget_left <= 0 else "answered"
        return update

    async def run_tools(state: AgentState) -> dict[str, Any]:
        messages = list(state["messages"])
        used = state["tool_calls_used"]
        for tc in messages[-1].get("tool_calls", []):
            name = tc["function"]["name"]
            args = _parse_args(tc["function"]["arguments"])
            if used >= max_tool_calls:
                content = "skipped: tool budget exhausted"
            else:
                used += 1
                res = await toolbox.call(name, args)
                metrics.tool_calls.labels(name, "ok" if res.ok else "error").inc()
                tracer.event(
                    "tool",
                    tool=name,
                    args=redact_obj(args),
                    ok=res.ok,
                    latency_s=round(res.latency_s, 3),
                    output_bytes=len(res.output.encode()),
                    excerpt=res.output[:300],
                )
                content = wrap_tool_output(name, res.output)
            messages.append(
                {"role": "tool", "tool_call_id": tc["id"], "name": name, "content": content}
            )
        return {"messages": messages, "tool_calls_used": used}

    def route(state: AgentState) -> str:
        return END if state.get("final") is not None else "tools"

    graph = StateGraph(AgentState)
    graph.add_node("agent", call_model)
    graph.add_node("tools", run_tools)
    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()
