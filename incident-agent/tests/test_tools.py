from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx

from agent.fixtures import FixtureTransport
from agent.readonly import build_backends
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
    paths = [r.url.path for r in transport.requests if r.url.host == "kubernetes.fixture"]
    assert paths and all(p.startswith("/api/v1/namespaces/dev/") for p in paths)
    # get_pod_status also reads CPU usage from Prometheus (item 2), pinned to dev too.
    prom = [r for r in transport.requests if r.url.host == "prometheus.fixture"]
    assert prom and all('namespace="dev"' in parse_qs(r.url.query.decode())["query"][0]
                        for r in prom)  # fmt: skip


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


# --- item 2 (incident mails 2026-11-28): pod age and CPU usage in get_pod_status -------

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def _auth_pod(started: datetime, cpu_limit: str = "250m") -> dict:
    stamp = started.isoformat().replace("+00:00", "Z")
    return {
        "metadata": {"name": "smarthr-auth-5d46579d68-5lp4p", "labels": {"app": "smarthr-auth"}},
        "spec": {"containers": [{"name": "auth", "resources": {"limits": {"cpu": cpu_limit}}}]},
        "status": {
            "phase": "Running",
            "startTime": stamp,
            "containerStatuses": [
                {
                    "name": "auth",
                    "ready": True,
                    "restartCount": 0,
                    "state": {"running": {"startedAt": stamp}},
                    "image": "anesbhd/smarthr-auth:x",
                }
            ],
        },
    }


def _usage(cores: float) -> dict:
    metric = {"pod": "smarthr-auth-5d46579d68-5lp4p", "container": "auth", "namespace": "dev"}
    return {
        "status": "success",
        "data": {"resultType": "vector", "result": [{"metric": metric, "value": [0, str(cores)]}]},
    }


def _series(value: float) -> dict:
    return _usage(value)  # same shape: one (pod, container) series


class _PromRouter(FixtureTransport):
    """Answers the usage and the throttle query of get_pod_status separately."""

    def __init__(self, cores: float | None, throttled: float | None) -> None:
        super().__init__()
        self.cores, self.throttled = cores, throttled

    async def handle_async_request(self, request):  # type: ignore[no-untyped-def]
        if request.url.host == "prometheus.fixture" and request.url.path == "/api/v1/query":
            self.requests.append(request)
            query = parse_qs(request.url.query.decode())["query"][0]
            value = self.throttled if "throttled" in query else self.cores
            if value is None:
                return httpx.Response(404, json={"error": "no fixture"})
            return httpx.Response(200, json=_series(value))
        return await super().handle_async_request(request)


async def _status(
    settings,
    started: datetime,
    cores: float | None,
    limit: str = "250m",
    throttled: float | None = None,
) -> str:
    transport = _PromRouter(cores, throttled)
    transport.add(
        "kubernetes.fixture", "/api/v1/namespaces/dev/pods", {"items": [_auth_pod(started, limit)]}
    )
    backends = build_backends(settings.endpoints, timeout=5, transport=transport)
    box = Toolbox(settings, backends, now=lambda: NOW)
    res = await box.call("get_pod_status", {"app": "smarthr-auth"})
    await backends.aclose()
    assert res.ok
    return res.output


async def test_pod_status_prints_start_time_and_age(settings) -> None:
    out = await _status(settings, NOW - timedelta(minutes=2), 0.005)
    assert "started=2026-11-28T11:58:00Z age=2m" in out
    assert "running_since=2026-11-28T11:58:00Z (2m)" in out
    assert "cpu_usage_5m=5m (2% of limit 250m)" in out


async def test_young_pod_low_usage_is_flagged_transient(settings) -> None:
    out = await _status(settings, NOW - timedelta(minutes=2), 0.005)
    assert "likely transient startup throttling" in out
    assert "limit is likely too low" not in out


async def test_old_pod_pinned_at_limit_is_not_transient(settings) -> None:
    out = await _status(settings, NOW - timedelta(hours=3), 0.249)
    assert "age=3h00m" in out
    assert "transient" not in out
    assert "limit is likely too low" in out


async def test_young_pod_pinned_at_limit_is_not_transient(settings) -> None:
    # Scenario 7: the 10m patch rolled out a new pod, so it was young, but usage sat at 10m.
    out = await _status(settings, NOW - timedelta(minutes=3), 0.0099, limit="10m")
    assert "cpu_usage_5m=9.9m (99% of limit 10m)" in out
    assert "transient" not in out
    assert "limit is likely too low" in out


async def test_usage_unknown_when_prometheus_has_no_series(settings) -> None:
    out = await _status(settings, NOW - timedelta(hours=1), None)
    assert "cpu_usage_5m=unknown" in out


# --- scenario 7 (2026-12-01 rerun): a throttle ratio of 90 % or more means the limit binds --


async def test_young_pod_fully_throttled_at_47_percent_usage_is_not_transient(settings) -> None:
    # The failed run: the 10m patch restarted operations, 2 min old, 4.7m of 10m, 100 % throttled.
    out = await _status(settings, NOW - timedelta(minutes=2), 0.0047, limit="10m", throttled=1.0)
    assert "cpu_usage_5m=4.7m (47% of limit 10m) throttled_5m=100%" in out
    assert "transient" not in out
    assert "limit is likely too low" in out


async def test_young_pod_partly_throttled_is_still_transient(settings) -> None:
    out = await _status(settings, NOW - timedelta(minutes=2), 0.005, throttled=0.62)
    assert "throttled_5m=62%" in out
    assert "likely transient startup throttling" in out
    assert "limit is likely too low" not in out


async def test_throttle_threshold_is_90_percent(settings) -> None:
    just_below = await _status(settings, NOW - timedelta(minutes=2), 0.005, throttled=0.89)
    at = await _status(settings, NOW - timedelta(minutes=2), 0.005, throttled=0.90)
    assert "transient" in just_below and "limit is likely too low" not in just_below
    assert "transient" not in at and "limit is likely too low" in at


async def test_old_pod_heavily_throttled_below_the_limit_is_flagged(settings) -> None:
    out = await _status(settings, NOW - timedelta(hours=3), 0.1, throttled=0.95)
    assert "limit is likely too low" in out


async def test_throttle_unknown_falls_back_to_usage_and_age(settings) -> None:
    out = await _status(settings, NOW - timedelta(minutes=2), 0.005, throttled=None)
    assert "throttled_5m=unknown" in out
    assert "likely transient startup throttling" in out
