from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.config import LogsConfig, OutputConfig, Settings
from agent.fixtures import FIXTURE_DIR, FIXTURE_ENDPOINTS, FixtureTransport
from agent.llm import LLMResponse, ToolCall
from agent.metrics import AgentMetrics
from agent.models import Alert
from agent.readonly import build_backends
from agent.tools import Toolbox

POD = "smarthr-employee-85f7bf468d-kjtg2"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        endpoints=FIXTURE_ENDPOINTS,
        logs=LogsConfig(),
        output=OutputConfig(console=False, report_dir=str(tmp_path / "reports")),
    )


@pytest.fixture
def transport() -> FixtureTransport:
    return FixtureTransport.from_file(FIXTURE_DIR / "employee-oomkilled.json")


@pytest.fixture
async def toolbox(settings: Settings, transport: FixtureTransport):
    backends = build_backends(settings.endpoints, timeout=5, transport=transport)
    yield Toolbox(settings, backends)
    await backends.aclose()


@pytest.fixture
def metrics() -> AgentMetrics:
    return AgentMetrics()


@pytest.fixture
def oom_alert() -> Alert:
    return Alert(
        labels={
            "alertname": "SmarthrPodOOMKilled",
            "severity": "critical",
            "namespace": "dev",
            "app": "smarthr-employee",
            "pod": POD,
        },
        annotations={"summary": f"Pod {POD} was OOMKilled"},
    )


def call(name: str, **args: object) -> LLMResponse:
    return LLMResponse("", [ToolCall(f"id-{name}", name, dict(args))])


def final(evidence: list[dict[str, str]], confidence: str = "high") -> LLMResponse:
    return LLMResponse(
        json.dumps(
            {
                "summary": "s",
                "probable_cause": "c",
                "confidence": confidence,
                "evidence": evidence,
                "suggested_fix": "f",
                "postmortems": [],
            }
        )
    )
