"""Prometheus metrics for the agent itself (PRD §6). Own registry so tests stay isolated."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Histogram


class AgentMetrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        r = self.registry
        self.alerts_received = Counter(
            "incident_agent_alerts_received_total", "Alerts received", ["source"], registry=r
        )
        self.alerts_skipped = Counter(
            "incident_agent_alerts_skipped_total",
            "Alerts not investigated",
            ["reason"],
            registry=r,
        )
        self.runs = Counter(
            "incident_agent_runs_total", "Finished investigations", ["status"], registry=r
        )
        self.run_duration = Histogram(
            "incident_agent_run_duration_seconds",
            "Investigation duration",
            buckets=(5, 10, 20, 30, 45, 60, 90, 120, 180),
            registry=r,
        )
        self.tool_calls = Counter(
            "incident_agent_tool_calls_total", "Tool calls", ["tool", "outcome"], registry=r
        )
        self.llm_requests = Counter(
            "incident_agent_llm_requests_total",
            "LLM requests",
            ["provider", "outcome"],
            registry=r,
        )
        self.llm_tokens = Counter(
            "incident_agent_llm_tokens_total", "LLM tokens", ["type"], registry=r
        )
