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


def _replicas(name: str, kind: str, desired: int, ready: int) -> dict:
    spec, status = (
        ("kube_statefulset_replicas", "kube_statefulset_status_replicas_ready")
        if kind == "statefulset"
        else ("kube_deployment_spec_replicas", "kube_deployment_status_replicas_available")
    )
    return {
        "status": "success",
        "data": {
            "resultType": "vector",
            "result": [
                {"metric": {"__name__": spec, kind: name}, "value": [0, str(desired)]},
                {"metric": {"__name__": status, kind: name}, "value": [0, str(ready)]},
            ],
        },
    }


async def test_no_pods_reports_scaled_to_zero(
    toolbox: Toolbox, transport: FixtureTransport
) -> None:
    # Scenario 4 (2026-11-28): redis scaled to 0 was read as "controller not recreating".
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods", {"items": []})
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods/smarthr-redis-0", None, 404)
    transport.add(
        "prometheus.fixture", "/api/v1/query", _replicas("smarthr-redis", "statefulset", 0, 0)
    )
    res = await toolbox.call("get_pod_status", {"pod": "smarthr-redis-0"})
    assert res.ok
    assert "no pods found" in res.output
    assert "workload statefulset/smarthr-redis: desired_replicas=0 ready_replicas=0" in res.output
    assert "scaled to 0" in res.output
    query = parse_qs(transport.requests[-1].url.query.decode())["query"][0]
    assert 'statefulset=~"smarthr-redis"' in query and 'namespace="dev"' in query


async def test_no_pods_with_desired_replicas_is_not_scale_down(
    toolbox: Toolbox, transport: FixtureTransport
) -> None:
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods", {"items": []})
    transport.add(
        "prometheus.fixture", "/api/v1/query", _replicas("smarthr-auth", "deployment", 1, 0)
    )
    res = await toolbox.call("get_pod_status", {"app": "smarthr-auth"})
    assert "workload deployment/smarthr-auth: desired_replicas=1 ready_replicas=0" in res.output
    assert "scaled to 0" not in res.output


async def test_no_pods_and_no_metrics(toolbox: Toolbox, transport: FixtureTransport) -> None:
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods", {"items": []})
    transport.add(
        "prometheus.fixture",
        "/api/v1/query",
        {"status": "success", "data": {"resultType": "vector", "result": []}},
    )
    res = await toolbox.call("get_pod_status", {"app": "smarthr-ghost"})
    assert res.ok and "no deployment or statefulset named smarthr-ghost" in res.output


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


def test_promql_cheatsheet_in_tool_description(toolbox: Toolbox) -> None:
    """D-48a: verified series reach the model through the tool schema, kept short."""
    from agent.tools import PROMQL_CHEATSHEET

    schema = next(s for s in toolbox.schemas() if s["function"]["name"] == "query_prometheus")
    desc = schema["function"]["description"]
    assert PROMQL_CHEATSHEET in desc
    assert len(PROMQL_CHEATSHEET.splitlines()) <= 25
    for name in (
        "nginx_ingress_controller_requests",
        "nginx_ingress_controller_request_duration_seconds_bucket",
        "container_cpu_cfs_throttled_periods_total",
        "container_cpu_cfs_periods_total",
        "kube_pod_container_resource_limits",
        'status=~"5.."',
        'service="smarthr-<app>"',
    ):
        assert name in desc


def _ev(kind: str, name: str, reason: str, ts: str, uid: str | None = None) -> dict:
    obj = {"kind": kind, "name": name} | ({"uid": uid} if uid else {})
    return {
        "involvedObject": obj,
        "reason": reason,
        "type": "Normal",
        "lastTimestamp": ts,
        "message": reason.lower(),
        "count": 1,
    }


def _pod(name: str, uid: str, created: str, rs: str | None = None) -> dict:
    meta = {"name": name, "uid": uid, "creationTimestamp": created, "labels": {"app": "x"}}
    if rs:
        meta["ownerReferences"] = [{"kind": "ReplicaSet", "name": rs}]
    return {"metadata": meta, "status": {}, "spec": {}}


async def test_events_drop_stale_generation(toolbox: Toolbox, transport: FixtureTransport) -> None:
    """D-48b: scenario 7 report mixed in readiness 404s from scenario 6's old ReplicaSet."""
    current = _pod(
        "smarthr-auth-5d46579d68-5lp4p", "u-new", "2026-11-28T00:50:00Z", "smarthr-auth-5d46579d68"
    )
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods", {"items": [current]})
    transport.add(
        "kubernetes.fixture",
        "/api/v1/namespaces/dev/events",
        {
            "items": [
                _ev(
                    "Pod",
                    "smarthr-auth-7d6c684f5c-kxh9s",
                    "Unhealthy",
                    "2026-11-28T00:27:00Z",
                    "u-old",
                ),
                _ev(
                    "ReplicaSet",
                    "smarthr-auth-7d6c684f5c",
                    "SuccessfulDelete",
                    "2026-11-28T00:29:00Z",
                ),
                _ev("Deployment", "smarthr-auth", "ScalingReplicaSet", "2026-11-28T00:25:21Z"),
                _ev("Deployment", "smarthr-auth", "ScalingReplicaSet", "2026-11-28T00:49:30Z"),
                _ev(
                    "ReplicaSet",
                    "smarthr-auth-5d46579d68",
                    "SuccessfulCreate",
                    "2026-11-28T00:49:59Z",
                ),
                _ev(
                    "Pod",
                    "smarthr-auth-5d46579d68-5lp4p",
                    "Started",
                    "2026-11-28T00:50:05Z",
                    "u-new",
                ),
            ]
        },
    )
    res = await toolbox.call("get_pod_events", {"app": "smarthr-auth"})
    assert res.ok
    assert "Unhealthy" not in res.output and "7d6c684f5c" not in res.output
    assert "Started" in res.output and "SuccessfulCreate" in res.output
    assert "00:49:30" in res.output and "00:25:21" not in res.output
    assert "3 events from pods/ReplicaSets that no longer exist" in res.output


async def test_events_statefulset_reused_name_filtered_by_uid(
    toolbox: Toolbox, transport: FixtureTransport
) -> None:
    current = _pod("smarthr-redis-0", "u-new", "2026-11-28T00:46:00Z")
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods/smarthr-redis-0", current)
    transport.add(
        "kubernetes.fixture",
        "/api/v1/namespaces/dev/events",
        {
            "items": [
                _ev("Pod", "smarthr-redis-0", "Killing", "2026-11-28T00:44:11Z", "u-old"),
                _ev("Pod", "smarthr-redis-0", "Started", "2026-11-28T00:46:05Z", "u-new"),
            ]
        },
    )
    res = await toolbox.call("get_pod_events", {"pod": "smarthr-redis-0"})
    assert "Started" in res.output and "Killing" not in res.output


async def test_events_kept_when_no_pod_exists(
    toolbox: Toolbox, transport: FixtureTransport
) -> None:
    """Scale to 0: the deletion events are the evidence, nothing is dropped (D-47)."""
    transport.add("kubernetes.fixture", "/api/v1/namespaces/dev/pods", {"items": []})
    transport.add(
        "kubernetes.fixture",
        "/api/v1/namespaces/dev/events",
        {
            "items": [
                _ev("Pod", "smarthr-redis-0", "Killing", "2026-11-28T00:44:11Z", "u-old"),
                _ev("StatefulSet", "smarthr-redis", "SuccessfulDelete", "2026-11-28T00:44:11Z"),
            ]
        },
    )
    res = await toolbox.call("get_pod_events", {"app": "smarthr-redis"})
    assert "Killing" in res.output and "SuccessfulDelete" in res.output
    assert "dropped" not in res.output
