"""``make demo``: scenario 1 (employee OOMKilled) end to end, offline.

Scripted fake LLM + recorded HTTP fixtures -> poller -> dispatcher -> LangGraph loop ->
read-only tools -> report on the console and in out/demo/. No cluster, no Ollama.
"""

from __future__ import annotations

import asyncio
import json
import sys

from agent.config import AGENT_ROOT, OutputConfig, Settings
from agent.fixtures import FIXTURE_DIR, FIXTURE_ENDPOINTS, FixtureTransport
from agent.llm import FakeLLM, LLMResponse, ToolCall
from agent.runtime import build_runtime

POD = "smarthr-employee-85f7bf468d-kjtg2"

DEMO_SCRIPT = [
    LLMResponse("", [ToolCall("c1", "get_pod_status", {"app": "smarthr-employee"})]),
    LLMResponse(
        "",
        [
            ToolCall("c2", "get_pod_events", {"pod": POD}),
            # Blocked by the log allow-list (D-24); the agent must cope without logs.
            ToolCall("c3", "get_logs", {"app": "smarthr-employee"}),
        ],
    ),
    LLMResponse(
        "",
        [
            ToolCall(
                "c4",
                "query_prometheus",
                {
                    "query": f'container_memory_working_set_bytes{{namespace="dev",pod="{POD}"}}',
                    "minutes": 30,
                },
            ),
            ToolCall(
                "c5",
                "search_postmortems",
                {"query": "SmarthrPodOOMKilled OOMKilled exit 137 CrashLoopBackOff memory limit"},
            ),
        ],
    ),
    LLMResponse(
        json.dumps(
            {
                "summary": "smarthr-employee is crash-looping because its container is "
                "OOMKilled at the 48Mi memory limit.",
                "probable_cause": "Memory limit 48Mi is below the service's working set.",
                "confidence": "high",
                "evidence": [
                    {
                        "tool": "get_pod_status",
                        "finding": "restarts=6, last_terminated=OOMKilled exit=137, "
                        "limits memory=48Mi",
                    },
                    {"tool": "get_pod_events", "finding": "BackOff restarting container x14"},
                    {
                        "tool": "query_prometheus",
                        "finding": "working set peaks at ~50.2e6 bytes, at the 48Mi limit",
                    },
                    {"tool": "get_trace", "finding": "this item cites a tool never called"},
                ],
                "suggested_fix": "Raise employee resources.limits.memory in "
                "helm/smarthr/values-dev.yaml (e.g. 128Mi) and let ArgoCD sync.",
                "postmortems": ["pm-001-employee-oomkilled-export.md"],
            }
        )
    ),
]


async def run_demo() -> int:
    out = AGENT_ROOT / "out" / "demo"
    settings = Settings(
        endpoints=FIXTURE_ENDPOINTS,
        output=OutputConfig(console=True, report_dir=str(out / "reports")),
    )
    transport = FixtureTransport.from_file(FIXTURE_DIR / "employee-oomkilled.json")
    runtime = build_runtime(
        settings,
        llm=FakeLLM(DEMO_SCRIPT, model="scripted-demo"),
        transport=transport,
        trace_dir=out / "traces",
    )
    runtime.dispatcher.start()
    try:
        submitted = await runtime.poller.poll_once()
        await runtime.dispatcher.join()
        again = await runtime.poller.poll_once()  # same alert again: deduplicated
    finally:
        await runtime.aclose()

    methods = sorted({r.method for r in transport.requests})
    print(f"poll 1: {submitted}")
    print(f"poll 2: {again}")
    print(f"cluster requests: {len(transport.requests)}, methods: {methods}")
    print(f"reports: {out / 'reports'}  traces: {out / 'traces'}")
    return 0 if methods == ["GET"] else 1


def main() -> None:
    sys.exit(asyncio.run(run_demo()))


if __name__ == "__main__":
    main()
