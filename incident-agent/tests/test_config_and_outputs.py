import io
import json
import os

import pytest
from pydantic import ValidationError

from agent.config import AGENT_ROOT, LLMConfig, LogsConfig, Settings, load_local_env, load_settings
from agent.llm import LLMError, OpenRouterLLM, build_llm
from agent.models import Alert, Evidence, Report
from agent.sinks import ConsoleSink, FileSink
from agent.tracing import JsonlTracer


@pytest.mark.parametrize("name", ["local.yaml", "dev.yaml"])
def test_shipped_configs_load(name: str) -> None:
    s = load_settings(AGENT_ROOT / "config" / name)
    assert s.namespace == "dev"
    assert "smarthr-document" in s.logs.excluded_apps
    assert s.limits.max_tool_calls == 8 and s.limits.run_timeout_s == 120


def test_namespace_must_be_dev() -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate({"namespace": "kube-system"})


def test_excluded_app_cannot_be_allowed() -> None:
    with pytest.raises(ValidationError):
        LogsConfig(allowed_apps=["smarthr-document"])


def test_openrouter_free_models_only() -> None:
    LLMConfig(provider="openrouter", model="a/b:free", fallback_models=["c/d:free"])
    with pytest.raises(ValidationError):
        LLMConfig(provider="openrouter", model="openai/gpt-4o")
    with pytest.raises(ValidationError):
        LLMConfig(provider="openrouter", model="a/b:free", fallback_models=["c/d"])


def test_openrouter_needs_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(LLMError):
        OpenRouterLLM(LLMConfig(provider="openrouter", model="a/b:free"))


def test_fake_provider_needs_script() -> None:
    with pytest.raises(LLMError):
        build_llm(LLMConfig(provider="fake"))


def test_local_env_loader(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_TEST_KEY", raising=False)
    f = tmp_path / "agent.local.env"
    f.write_text("# comment\nexport AGENT_TEST_KEY='value-1'\n")
    assert load_local_env(f) == ["AGENT_TEST_KEY"]
    assert os.environ["AGENT_TEST_KEY"] == "value-1"
    assert load_local_env(tmp_path / "missing.env") == []


def _report() -> Report:
    return Report(
        alert=Alert(labels={"alertname": "SmarthrPodOOMKilled", "namespace": "dev", "pod": "p"}),
        status="complete",
        summary="s",
        probable_cause="c",
        confidence="high",
        evidence=[Evidence(tool="get_pod_status", finding="OOMKilled")],
        suggested_fix="raise limit",
    )


def test_sinks(tmp_path) -> None:
    report = _report()
    buf = io.StringIO()
    ConsoleSink(buf).emit(report)
    assert "# SmarthrPodOOMKilled · dev/p" in buf.getvalue()
    FileSink(tmp_path).emit(report)
    md = list(tmp_path.glob("*.md"))
    js = list(tmp_path.glob("*.json"))
    assert len(md) == len(js) == 1
    assert json.loads(js[0].read_text())["incident_id"] == report.incident_id


def test_jsonl_tracer(tmp_path) -> None:
    t = JsonlTracer("inc1", tmp_path)
    t.event("tool", tool="get_pod_status", ok=True)
    t.event("report", status="complete")
    t.close()
    lines = [json.loads(x) for x in (tmp_path / "inc1.jsonl").read_text().splitlines()]
    assert [x["kind"] for x in lines] == ["tool", "report"]
    assert all(x["incident"] == "inc1" for x in lines)


async def test_provider_none_reports_raw_alert() -> None:
    llm = build_llm(LLMConfig(provider="none"))
    with pytest.raises(LLMError, match="disabled"):
        await llm.chat([], [])


def test_requirements_match_lock() -> None:
    """requirements.txt (used by the Dockerfile) must be exported from the current uv.lock."""
    import shutil
    import subprocess

    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv not installed")
    out = subprocess.run(  # noqa: S603 (fixed argv)
        [uv, "export", "--frozen", "--no-dev", "--format", "requirements-txt", "-q"],
        cwd=AGENT_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    body = lambda t: [ln for ln in t.splitlines() if not ln.startswith("#")]  # noqa: E731
    assert body(out) == body((AGENT_ROOT / "requirements.txt").read_text())


async def test_openrouter_retries_429_then_succeeds() -> None:
    import httpx

    from agent.llm import OpenRouterLLM

    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return httpx.Response(
            200,
            json={
                "model": "a/b:free",
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            },
        )

    cfg = LLMConfig(provider="openrouter", model="a/b:free")
    client = httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(handler))
    llm = OpenRouterLLM(cfg, client=client, api_key="test")
    llm.retry_delays_s = (0.0, 0.0)
    resp = await llm.chat([{"role": "user", "content": "hi"}], [])
    assert resp.content == "ok" and calls["n"] == 2


async def test_openrouter_gives_up_after_retries() -> None:
    import httpx

    from agent.llm import OpenRouterLLM

    client = httpx.AsyncClient(
        base_url="https://x",
        transport=httpx.MockTransport(lambda r: httpx.Response(429, json={"error": {}})),
    )
    llm = OpenRouterLLM(
        LLMConfig(provider="openrouter", model="a/b:free"), client=client, api_key="t"
    )
    llm.retry_delays_s = (0.0, 0.0)
    with pytest.raises(LLMError):
        await llm.chat([{"role": "user", "content": "hi"}], [])
