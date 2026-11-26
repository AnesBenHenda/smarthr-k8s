from urllib.parse import parse_qs

from agent.fixtures import FixtureTransport
from agent.tools import Toolbox, cap_output

from .conftest import POD


async def test_pod_status_by_app(toolbox: Toolbox) -> None:
    res = await toolbox.call("get_pod_status", {"app": "smarthr-employee"})
    assert res.ok
    assert "last_terminated=OOMKilled exit=137" in res.output
    assert "restarts=6" in res.output
    assert '"memory": "48Mi"' in res.output
    assert "state=waiting(CrashLoopBackOff)" in res.output


async def test_pod_status_needs_pod_or_app(toolbox: Toolbox) -> None:
    res = await toolbox.call("get_pod_status", {})
    assert not res.ok and "pod or app" in res.output


async def test_invalid_names_rejected(toolbox: Toolbox, transport: FixtureTransport) -> None:
    for bad in ["../secrets", "a b", "UPPER", 'x"}', ""]:
        res = await toolbox.call("get_pod_status", {"pod": bad})
        assert not res.ok
    assert transport.requests == []


async def test_events_filtered_to_pod(toolbox: Toolbox) -> None:
    res = await toolbox.call("get_pod_events", {"pod": POD})
    assert "BackOff" in res.output
    assert "smarthr-auth" not in res.output


async def test_namespace_is_pinned(toolbox: Toolbox, transport: FixtureTransport) -> None:
    await toolbox.call("get_pod_status", {"app": "smarthr-employee"})
    await toolbox.call("get_pod_events", {"app": "smarthr-employee"})
    paths = [r.url.path for r in transport.requests]
    assert paths and all(p.startswith("/api/v1/namespaces/dev/") for p in paths)


async def test_logs_allow_list(toolbox: Toolbox, transport: FixtureTransport) -> None:
    for app in ["smarthr-document", "smarthr-employee", "smarthr-recruitment", "unknown-app"]:
        res = await toolbox.call("get_logs", {"app": app})
        assert not res.ok and "allow-list" in res.output
    assert transport.requests == []  # rejected before any query
    res = await toolbox.call("get_logs", {"app": "smarthr-auth"})
    assert res.ok and "absence of logs is unknown" in res.output


async def test_logql_is_built_and_escaped(toolbox: Toolbox, transport: FixtureTransport) -> None:
    await toolbox.call(
        "get_logs",
        {"app": "smarthr-auth", "contains": 'x"} or {namespace="kube-system', "level": "error"},
    )
    query = parse_qs(transport.requests[-1].url.query.decode())["query"][0]
    assert query.startswith('{namespace="dev", app="smarthr-auth"}')
    assert '|= "x\\"} or {namespace=\\"kube-system"' in query
    assert query.endswith('| json | levelname="ERROR"')


async def test_logs_output_is_redacted(toolbox: Toolbox, transport: FixtureTransport) -> None:
    transport.add(
        "loki.fixture",
        "/loki/api/v1/query_range",
        {
            "status": "success",
            "data": {
                "result": [
                    {
                        "stream": {"pod": "smarthr-auth-1"},
                        "values": [
                            ["1795700000000000000", '{"msg":"login failed","email":"a@b.io"}']
                        ],
                    }
                ]
            },
        },
    )
    res = await toolbox.call("get_logs", {"app": "smarthr-auth"})
    assert "a@b.io" not in res.output and "<EMAIL>" in res.output


async def test_prometheus_range_summary(toolbox: Toolbox) -> None:
    res = await toolbox.call(
        "query_prometheus", {"query": "container_memory_working_set_bytes", "minutes": 30}
    )
    assert "max=5.02e+07" in res.output and "points=7" in res.output


async def test_prometheus_instant(toolbox: Toolbox) -> None:
    res = await toolbox.call("query_prometheus", {"query": "kube_pod_container_status_restarts"})
    assert "value=6" in res.output


async def test_trace_missing_is_unknown(toolbox: Toolbox) -> None:
    res = await toolbox.call("get_trace", {"service": "smarthr-auth"})
    assert res.ok and res.output.startswith("UNKNOWN") and "not evidence" in res.output


async def test_trace_finds_first_failing_span(
    toolbox: Toolbox, transport: FixtureTransport
) -> None:
    def span(name: str, start: int, error: bool) -> dict:
        return {
            "traceId": "abc123",
            "name": name,
            "startTimeUnixNano": str(start),
            "endTimeUnixNano": str(start + 5_000_000),
            "status": {"code": "STATUS_CODE_ERROR", "message": "conn refused"} if error else {},
        }

    transport.add(
        "jaeger.fixture",
        "/api/v3/traces",
        {
            "result": {
                "resourceSpans": [
                    {
                        "resource": {
                            "attributes": [
                                {"key": "service.name", "value": {"stringValue": "auth"}}
                            ]
                        },
                        "scopeSpans": [
                            {
                                "spans": [
                                    span("POST /login", 100, True),
                                    span("SELECT users", 50, True),
                                    span("GET /health", 10, False),
                                ]
                            }
                        ],
                    }
                ]
            }
        },
    )
    res = await toolbox.call("get_trace", {"service": "smarthr-auth"})
    assert "2 error spans" in res.output
    assert "first failing span: auth 'SELECT users'" in res.output


async def test_unknown_tool(toolbox: Toolbox) -> None:
    res = await toolbox.call("delete_pod", {"pod": POD})
    assert not res.ok and "unknown tool" in res.output


def test_cap_output() -> None:
    text = "\n".join(f"line {i}" for i in range(100))
    out = cap_output(text, max_lines=10, max_bytes=10_000)
    assert out.count("\n") == 10 and "truncated 90 more lines" in out
    assert len(cap_output("x" * 5000, 10, 100).encode()) < 200


def test_tool_schemas(toolbox: Toolbox) -> None:
    names = [s["function"]["name"] for s in toolbox.schemas()]
    assert names == [
        "query_prometheus",
        "get_pod_status",
        "get_pod_events",
        "get_logs",
        "get_trace",
    ]
