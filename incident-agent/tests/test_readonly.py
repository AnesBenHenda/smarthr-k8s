"""G3: the agent can never write to the cluster. These tests fail on any write call."""

import ast
from pathlib import Path

import httpx
import pytest

from agent.config import AGENT_ROOT
from agent.fixtures import FIXTURE_ENDPOINTS, FixtureTransport
from agent.readonly import ReadOnlyViolationError, build_backends

WRITE_METHODS = ["POST", "PUT", "PATCH", "DELETE"]


@pytest.mark.parametrize("method", WRITE_METHODS)
async def test_every_backend_blocks_writes(method: str) -> None:
    transport = FixtureTransport()
    backends = build_backends(FIXTURE_ENDPOINTS, timeout=5, transport=transport)
    try:
        for client in backends.all():
            with pytest.raises(ReadOnlyViolationError):
                await client.request(method, "/anything")
    finally:
        await backends.aclose()
    assert transport.requests == []  # nothing left the process


async def test_get_passes() -> None:
    transport = FixtureTransport()
    transport.add("prometheus.fixture", "/api/v1/alerts", {"data": {"alerts": []}})
    backends = build_backends(FIXTURE_ENDPOINTS, timeout=5, transport=transport)
    resp = await backends.prometheus.get("/api/v1/alerts")
    await backends.aclose()
    assert resp.status_code == 200


async def test_full_demo_sends_only_get(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    original = FixtureTransport.handle_async_request

    async def spy(self: FixtureTransport, request: httpx.Request) -> httpx.Response:
        seen.append(request.method)
        return await original(self, request)

    monkeypatch.setattr(FixtureTransport, "handle_async_request", spy)
    from agent.demo import run_demo

    assert await run_demo() == 0
    assert seen and set(seen) == {"GET"}


# Static check: only llm.py may issue non-GET HTTP calls (to the LLM, never the cluster).
_WRITE_ATTRS = {"post", "put", "patch", "delete", "request", "stream", "send"}
_ALLOWED_FILES = {"llm.py"}


def _agent_sources() -> list[Path]:
    return sorted((AGENT_ROOT / "agent").glob("*.py"))


@pytest.mark.parametrize("path", _agent_sources(), ids=lambda p: p.name)
def test_no_write_calls_in_source(path: Path) -> None:
    if path.name in _ALLOWED_FILES:
        return
    tree = ast.parse(path.read_text(encoding="utf-8"))
    # Route decorators such as FastAPI's @app.post("/alert") define inbound endpoints.
    decorators = {
        id(d)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        for d in node.decorator_list
    }
    offenders = [
        f"{path.name}:{node.lineno} .{node.func.attr}()"
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in _WRITE_ATTRS
        and id(node) not in decorators
    ]
    assert offenders == []


def test_no_kubernetes_client_library() -> None:
    """All cluster access goes through readonly.py; no SDK with write methods."""
    for path in _agent_sources():
        text = path.read_text(encoding="utf-8")
        assert "import kubernetes" not in text and "from kubernetes" not in text
