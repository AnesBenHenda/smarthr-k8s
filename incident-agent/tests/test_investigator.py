import json

from agent.config import LimitsConfig, Settings
from agent.investigator import (
    RETRY_NUDGE,
    Investigator,
    extract_json,
    is_report,
    render_alert,
)
from agent.llm import BudgetedLLM, FakeLLM, LLMResponse
from agent.metrics import AgentMetrics
from agent.models import Alert
from agent.sinks import MemorySink
from agent.tools import Toolbox
from agent.tracing import MemoryTracer

from .conftest import POD, call, final


def make(
    settings: Settings, toolbox: Toolbox, llm: object, metrics: AgentMetrics
) -> tuple[Investigator, MemorySink, list[MemoryTracer]]:
    sink = MemorySink()
    tracers: list[MemoryTracer] = []

    def factory(incident_id: str) -> MemoryTracer:
        tracers.append(MemoryTracer(incident_id))
        return tracers[-1]

    inv = Investigator(settings, llm, toolbox, [sink], metrics, factory)  # type: ignore[arg-type]
    return inv, sink, tracers


async def test_happy_path(settings, toolbox, metrics, oom_alert) -> None:
    llm = FakeLLM(
        [
            call("get_pod_status", app="smarthr-employee"),
            final([{"tool": "get_pod_status", "finding": "OOMKilled"}]),
        ]
    )
    inv, sink, tracers = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "complete" and report.confidence == "high"
    assert report.tool_calls == 1
    assert sink.reports == [report]
    kinds = [e["kind"] for e in tracers[0].events]
    assert kinds == ["alert", "llm", "tool", "llm", "report"]


async def test_tool_budget_enforced(settings, toolbox, metrics, oom_alert) -> None:
    def always_tools(messages: list[dict]) -> LLMResponse:
        if messages[-1]["role"] == "user" and "budget exhausted" in messages[-1]["content"]:
            return final([{"tool": "get_pod_status", "finding": "restarts=6"}], "medium")
        return call("get_pod_status", pod=POD)

    llm = FakeLLM(always_tools)
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.tool_calls == settings.limits.max_tool_calls == 8
    assert report.status == "complete" and report.confidence == "medium"
    # the last request carries no tools
    assert len(llm.seen) == 9


async def test_parallel_calls_beyond_budget_are_skipped(toolbox, metrics, oom_alert) -> None:
    settings = Settings(endpoints=toolbox.settings.endpoints, limits=LimitsConfig(max_tool_calls=2))
    many = LLMResponse("", [call("get_pod_status", pod=POD).tool_calls[0]] * 5)
    llm = FakeLLM([many, final([{"tool": "get_pod_status", "finding": "x"}])])
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.tool_calls == 2
    tool_msgs = [m for m in llm.seen[-1] if m["role"] == "tool"]
    assert sum("skipped: tool budget exhausted" in m["content"] for m in tool_msgs) == 3


async def test_timeout(toolbox, metrics, oom_alert) -> None:
    settings = Settings(
        endpoints=toolbox.settings.endpoints, limits=LimitsConfig(run_timeout_s=0.2)
    )
    llm = FakeLLM([final([])], delay_s=5)
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "timeout" and report.confidence == "low"


async def test_llm_unavailable_posts_raw_alert(settings, toolbox, metrics, oom_alert) -> None:
    inv, sink, _ = make(settings, toolbox, FakeLLM([], fail=True), metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "llm_unavailable"
    assert POD in report.summary
    assert sink.reports  # FR-15: still reported


async def test_daily_cap(settings, toolbox, metrics, oom_alert) -> None:
    llm = BudgetedLLM(FakeLLM([final([])] * 5), daily_cap=1)
    inv, _, _ = make(settings, toolbox, llm, metrics)
    assert (await inv.investigate(oom_alert)).status == "insufficient_evidence"
    second = await inv.investigate(oom_alert)
    assert second.status == "llm_unavailable" and "cap" in second.note


async def test_unbacked_evidence_dropped(settings, toolbox, metrics, oom_alert) -> None:
    llm = FakeLLM([final([{"tool": "get_logs", "finding": "made up"}], "high")])
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "insufficient_evidence"
    assert report.confidence == "low" and report.evidence == []
    assert "dropped 1" in report.note


async def test_unparseable_answer(settings, toolbox, metrics, oom_alert) -> None:
    inv, _, _ = make(settings, toolbox, FakeLLM([LLMResponse("I think it is DNS")]), metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "insufficient_evidence"


async def test_llm_never_sees_secrets(settings, toolbox, transport, metrics) -> None:
    transport.add(
        "loki.fixture",
        "/loki/api/v1/query_range",
        {
            "data": {
                "result": [
                    {
                        "stream": {"pod": "p"},
                        "values": [
                            [
                                "1795700000000000000",
                                "login failed for x@y.com token=abc123 postgresql://u:pw@db:5432/x",
                            ]
                        ],
                    }
                ]
            }
        },
    )
    alert = Alert(
        labels={"alertname": "SmarthrHighAuthFailureRate", "namespace": "dev", "app": "auth"},
        annotations={"description": "seen from admin@corp.io"},
    )
    llm = FakeLLM([call("get_logs", app="smarthr-auth"), final([])])
    inv, _, _ = make(settings, toolbox, llm, metrics)
    await inv.investigate(alert)
    sent = json.dumps(llm.seen)
    for secret in ["x@y.com", "abc123", "u:pw@db", "admin@corp.io"]:
        assert secret not in sent


async def test_tool_output_marked_untrusted(settings, toolbox, metrics, oom_alert) -> None:
    llm = FakeLLM([call("get_pod_status", app="smarthr-employee"), final([])])
    inv, _, _ = make(settings, toolbox, llm, metrics)
    await inv.investigate(oom_alert)
    tool_msg = next(m for m in llm.seen[-1] if m["role"] == "tool")
    assert tool_msg["content"].startswith('<tool_output tool="get_pod_status" trust="untrusted">')


def test_system_prompt_rendered(settings, toolbox, metrics) -> None:
    inv, _, _ = make(settings, toolbox, FakeLLM([]), metrics)
    assert "$" not in inv.system_prompt
    assert "smarthr-document" in inv.system_prompt and "at most 8 tool calls" in inv.system_prompt


def test_extract_json_variants() -> None:
    assert extract_json('<think>hmm {"a": 0}</think>{"a": 1}') == {"a": 1}
    assert extract_json('Here:\n```json\n{"a": 2}\n```') == {"a": 2}
    assert extract_json("no json") is None


# --- item 1 (incident mails 2026-11-28): one nudge retry for an unparseable answer ----


async def test_unparseable_then_valid_retries_once(settings, toolbox, metrics, oom_alert) -> None:
    llm = BudgetedLLM(
        FakeLLM(
            [
                call("get_pod_status", app="smarthr-employee"),
                LLMResponse("The pod was OOMKilled, I am fairly sure."),
                final([{"tool": "get_pod_status", "finding": "OOMKilled"}]),
            ]
        ),
        daily_cap=45,
    )
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "complete" and report.evidence
    assert llm.used == 3  # the retry is one more request against the daily cap
    nudge = llm.inner.seen[-1][-1]  # type: ignore[attr-defined]
    assert nudge["role"] == "user" and nudge["content"] == RETRY_NUDGE
    assert "retried" in report.note


async def test_both_answers_unparseable_gives_fallback(
    settings, toolbox, metrics, oom_alert
) -> None:
    llm = BudgetedLLM(FakeLLM([LLMResponse("DNS?"), LLMResponse("still not JSON")]), 45)
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert report.status == "insufficient_evidence"
    assert "did not return a parseable report" in report.summary
    assert llm.used == 2  # exactly one retry


async def test_no_retry_when_cap_reached(settings, toolbox, metrics, oom_alert) -> None:
    inner = FakeLLM([LLMResponse("DNS?"), final([{"tool": "get_pod_status", "finding": "x"}])])
    llm = BudgetedLLM(inner, daily_cap=1)
    inv, _, _ = make(settings, toolbox, llm, metrics)
    report = await inv.investigate(oom_alert)
    assert len(inner.seen) == 1 and llm.used == 1  # the cap blocked the retry
    assert "did not return a parseable report" in report.summary
    assert "cap" in report.note


def test_json_without_report_fields_is_not_valid() -> None:
    assert not is_report(extract_json('{"tool": "get_pod_status"}'))
    assert is_report(extract_json('{"summary": "s", "probable_cause": "c"}'))


# --- item 2: transient startup throttling ------------------------------------------


def test_startup_hint_for_throttling_latency_and_error_alerts() -> None:
    for name in ("SmarthrCPUThrottling", "SmarthrHighLatency", "SmarthrHighErrorRate"):
        text = render_alert(Alert(labels={"alertname": name, "app": "smarthr-auth"}), 5)
        assert "likely transient startup throttling" in text and "get_pod_status" in text
        assert "medium" in text
    other = render_alert(Alert(labels={"alertname": "SmarthrPodOOMKilled"}), 5)
    assert "transient" not in other


def test_system_prompt_has_startup_throttling_rule(settings, toolbox, metrics) -> None:
    inv, _, _ = make(settings, toolbox, FakeLLM([]), metrics)
    prompt = inv.system_prompt
    assert "likely transient startup throttling" in prompt
    assert "10 minutes" in prompt and "up longer" in prompt


def test_prompt_and_hint_name_the_throttle_ratio_rule(settings, toolbox, metrics) -> None:
    inv, _, _ = make(settings, toolbox, FakeLLM([]), metrics)
    hint = render_alert(Alert(labels={"alertname": "SmarthrCPUThrottling"}), 5)
    for text in (inv.system_prompt, hint):
        assert "throttled_5m" in text and "90 %" in text
