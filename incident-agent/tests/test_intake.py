"""Dispatcher (dedup, concurrency, queue), poller and the FastAPI app."""

import asyncio
import time

from fastapi.testclient import TestClient

from agent.app import create_app
from agent.config import LimitsConfig, PollerConfig, Settings
from agent.dispatcher import Dispatcher
from agent.fixtures import FIXTURE_ENDPOINTS, FixtureTransport
from agent.llm import FakeLLM
from agent.metrics import AgentMetrics
from agent.models import Alert
from agent.poller import AlertPoller
from agent.readonly import build_backends
from agent.runtime import build_runtime
from agent.sinks import MemorySink

from .conftest import final


def alert(name: str = "SmarthrPodNotReady", pod: str = "p1", ns: str = "dev") -> Alert:
    return Alert(labels={"alertname": name, "namespace": ns, "pod": pod, "app": "smarthr-auth"})


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


async def noop(_: Alert) -> None:
    return None


async def test_dedup_window() -> None:
    clock = Clock()
    d = Dispatcher(noop, LimitsConfig(dedup_window_s=600), AgentMetrics(), clock=clock)
    assert d.submit(alert(), "t") == "accepted"
    clock.t = 599
    assert d.submit(alert(), "t") == "deduped"
    assert d.submit(alert(pod="p2"), "t") == "accepted"
    clock.t = 601
    assert d.submit(alert(), "t") == "accepted"


def test_dedup_key_falls_back_to_workload() -> None:
    a = Alert(
        labels={
            "alertname": "SmarthrStatefulSetUnavailable",
            "namespace": "dev",
            "app": "",
            "statefulset": "smarthr-postgres",
        }
    )
    assert a.app == "smarthr-postgres"
    assert a.dedup_key == "SmarthrStatefulSetUnavailable|dev|smarthr-postgres"


async def test_concurrency_limit() -> None:
    release = asyncio.Event()

    async def slow(_: Alert) -> None:
        await release.wait()

    d = Dispatcher(slow, LimitsConfig(max_concurrent_runs=2), AgentMetrics())
    d.start()
    for i in range(5):
        d.submit(alert(pod=f"p{i}"), "t")
    await asyncio.sleep(0.05)
    assert d.active == 2
    release.set()
    await d.join()
    await d.stop()
    assert d.max_active_seen == 2


async def test_queue_full_is_counted_not_marked_seen() -> None:
    metrics = AgentMetrics()
    d = Dispatcher(noop, LimitsConfig(queue_size=1), metrics)  # workers not started
    assert d.submit(alert(pod="a"), "t") == "accepted"
    assert d.submit(alert(pod="b"), "t") == "queue_full"
    assert metrics.alerts_skipped.labels("queue_full")._value.get() == 1


async def test_poller_filters() -> None:
    transport = FixtureTransport()
    raw = [
        {**alert("SmarthrPodOOMKilled").model_dump(), "state": "firing"},
        {**alert("SmarthrPodNotReady", pod="x").model_dump(), "state": "pending"},
        {**alert("KubePodCrashLooping").model_dump(), "state": "firing"},
        {**alert("SmarthrHighLatency", ns="monitoring").model_dump(), "state": "firing"},
    ]
    transport.add("prometheus.fixture", "/api/v1/alerts", {"data": {"alerts": raw}})
    backends = build_backends(FIXTURE_ENDPOINTS, timeout=5, transport=transport)
    d = Dispatcher(noop, LimitsConfig(), AgentMetrics())
    poller = AlertPoller(backends.prometheus, d, namespace="dev", prefix="Smarthr", interval_s=30)
    result = await poller.poll_once()
    await backends.aclose()
    assert result == {"SmarthrPodOOMKilled|dev|p1": "accepted"}


def test_app_endpoints(tmp_path) -> None:
    settings = Settings(endpoints=FIXTURE_ENDPOINTS, poller=PollerConfig(enabled=False))
    sink = MemorySink()
    runtime = build_runtime(
        settings,
        llm=FakeLLM(lambda _m: final([])),
        transport=FixtureTransport(),
        sinks=[sink],
        trace_dir=tmp_path,
    )
    body = {
        "labels": {"alertname": "SmarthrPodNotReady", "namespace": "dev", "pod": "p1"},
        "annotations": {"summary": "x"},
    }
    with TestClient(create_app(runtime)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
        first = client.post("/alert", json=body)
        assert first.status_code == 202
        assert first.json()["results"][0]["status"] == "accepted"
        again = client.post("/alert", json={"alerts": [body]})
        assert again.json()["results"][0]["status"] == "deduped"
        other = {**body, "labels": {**body["labels"], "namespace": "kube-system"}}
        assert client.post("/alert", json=other).json()["results"][0]["status"] == (
            "rejected_namespace"
        )
        assert client.post("/alert", json={"labels": "nope"}).status_code == 422
        text = client.get("/metrics").text
        assert "incident_agent_alerts_received_total" in text
    assert len(sink.reports) == 1


async def test_dedup_by_app_groups_one_fault() -> None:
    d = Dispatcher(noop, LimitsConfig(dedup_by="app"), AgentMetrics(), clock=Clock())
    oom = Alert(
        labels={
            "alertname": "SmarthrPodOOMKilled",
            "namespace": "dev",
            "app": "smarthr-employee",
            "pod": "p1",
        }
    )
    unavailable = Alert(
        labels={
            "alertname": "SmarthrDeploymentUnavailable",
            "namespace": "dev",
            "app": "",
            "deployment": "smarthr-employee",
        }
    )
    other = Alert(
        labels={
            "alertname": "SmarthrPodNotReady",
            "namespace": "dev",
            "app": "smarthr-auth",
            "pod": "p2",
        }
    )
    assert d.submit(oom, "t") == "accepted"
    assert d.submit(unavailable, "t") == "deduped"  # same app via the deployment label
    assert d.submit(other, "t") == "accepted"


async def test_global_cooldown_defers_without_marking_seen() -> None:
    clock = Clock()
    metrics = AgentMetrics()
    d = Dispatcher(noop, LimitsConfig(global_cooldown_s=300), metrics, clock=clock)
    assert d.submit(alert(pod="a"), "t") == "accepted"
    clock.t = 100
    assert d.submit(alert(pod="b"), "t") == "cooldown"
    assert metrics.alerts_skipped.labels("cooldown")._value.get() == 1
    clock.t = 301
    assert d.submit(alert(pod="b"), "t") == "accepted"  # retried after the cooldown


def _auth(name: str, pod: str = "p1") -> Alert:
    return Alert(labels={"alertname": name, "namespace": "dev", "app": "smarthr-auth", "pod": pod})


async def test_batch_investigates_most_specific_alert_first() -> None:
    # Scenario 6 (2026-11-28): CPU throttling on startup fired next to the real cause.
    d = Dispatcher(noop, LimitsConfig(dedup_by="app"), AgentMetrics(), clock=Clock())
    result = d.submit_batch([_auth("SmarthrCPUThrottling"), _auth("SmarthrPodNotReady")], "t")
    assert result == {
        "SmarthrPodNotReady|dev|p1": "accepted",
        "SmarthrCPUThrottling|dev|p1": "deduped",
    }
    seen = [d._queue.get_nowait() for _ in range(d._queue.qsize())]
    assert [a.alertname for a in seen] == ["SmarthrPodNotReady"]
    assert seen[0].related == ["SmarthrCPUThrottling"]


async def test_more_specific_alert_escalates_past_dedup_and_cooldown() -> None:
    clock = Clock()
    limits = LimitsConfig(dedup_by="app", global_cooldown_s=300)
    d = Dispatcher(noop, limits, AgentMetrics(), clock=clock)
    assert d.submit(_auth("SmarthrCPUThrottling"), "t") == "accepted"
    clock.t = 60
    assert d.submit(_auth("SmarthrCPUThrottling"), "t") == "deduped"
    assert d.submit(_auth("SmarthrPodNotReady"), "t") == "escalated"
    clock.t = 120
    # same or lower tier stays deduped; another app still waits for the cooldown
    assert d.submit(_auth("SmarthrImagePullBackOff"), "t") == "deduped"
    assert d.submit(_auth("SmarthrDeploymentUnavailable"), "t") == "deduped"
    other = Alert(labels={"alertname": "SmarthrPodNotReady", "namespace": "dev", "app": "x"})
    assert d.submit(other, "t") == "cooldown"


def test_related_alerts_in_prompt() -> None:
    from agent.investigator import THROTTLING_HINT, render_alert

    a = _auth("SmarthrPodNotReady")
    assert "Other alerts" not in render_alert(a, 5)
    a.related = ["SmarthrDeploymentUnavailable"]
    prompt = render_alert(a, 5)
    assert "Other alerts for the same app" in prompt
    assert "SmarthrDeploymentUnavailable" in prompt and THROTTLING_HINT not in prompt


def _ops(name: str, state: str, description: str) -> Alert:
    return Alert(
        labels={"alertname": name, "namespace": "dev", "app": "smarthr-operations"},
        annotations={"description": description},
        state=state,
    )


async def test_same_tier_pending_throttling_reaches_prompt() -> None:
    """D-48c: scenario 7, 5xx fired while CPU throttling was still pending."""
    from agent.investigator import THROTTLING_HINT, render_alert

    d = Dispatcher(noop, LimitsConfig(dedup_by="app"), AgentMetrics(), clock=Clock())
    errors = _ops("SmarthrHighErrorRate", "firing", "33% of requests return 5xx")
    latency = _ops("SmarthrHighLatency", "firing", "p95 above 2s")
    throttling = _ops("SmarthrCPUThrottling", "pending", "operations throttled 92%")
    result = d.submit_batch([errors, latency], "t", context=[throttling])
    assert list(result.values()) == ["accepted", "deduped"]
    sent = d._queue.get_nowait()
    assert sent.alertname == "SmarthrHighErrorRate"
    assert sent.related == ["SmarthrCPUThrottling", "SmarthrHighLatency"]
    assert sent.related_details[0] == "SmarthrCPUThrottling (pending): operations throttled 92%"
    prompt = render_alert(sent, 5)
    assert "operations throttled 92%" in prompt and "p95 above 2s" in prompt
    assert THROTTLING_HINT in prompt
    assert "SmarthrCPUThrottling" not in result  # pending alerts are never investigated


def test_throttling_hint_when_main_alert_is_throttling() -> None:
    from agent.investigator import THROTTLING_HINT, render_alert

    assert THROTTLING_HINT in render_alert(_ops("SmarthrCPUThrottling", "firing", "x"), 5)


async def test_poller_passes_pending_as_context_only() -> None:
    transport = FixtureTransport()
    raw = [
        {**_ops("SmarthrHighErrorRate", "firing", "5xx").model_dump()},
        {**_ops("SmarthrCPUThrottling", "pending", "throttled").model_dump()},
    ]
    transport.add("prometheus.fixture", "/api/v1/alerts", {"data": {"alerts": raw}})
    backends = build_backends(FIXTURE_ENDPOINTS, timeout=5, transport=transport)
    d = Dispatcher(noop, LimitsConfig(), AgentMetrics())
    poller = AlertPoller(backends.prometheus, d, namespace="dev", prefix="Smarthr", interval_s=30)
    result = await poller.poll_once()
    await backends.aclose()
    assert result == {"SmarthrHighErrorRate|dev|smarthr-operations": "accepted"}
    assert d._queue.get_nowait().related == ["SmarthrCPUThrottling"]


def test_default_limits_unchanged() -> None:
    limits = LimitsConfig()
    assert (limits.max_tool_calls, limits.dedup_by, limits.global_cooldown_s) == (8, "alert", 0.0)


# --- Alertmanager webhook (D-56): same /alert endpoint, resolved alerts are ignored ----


def _am_alert(name: str, status: str = "firing", app: str = "smarthr-redis") -> dict:
    return {
        "status": status,
        "labels": {"alertname": name, "namespace": "dev", "app": app, "severity": "critical"},
        "annotations": {"summary": "x"},
        "startsAt": "2026-12-01T22:00:00.123Z",
        "endsAt": "0001-01-01T00:00:00Z",
        "generatorURL": "http://prometheus/graph",
        "fingerprint": "abc123",
    }


def _wait_reports(sink: MemorySink, n: int, timeout_s: float = 3.0) -> None:
    """Shutdown does not wait for a running investigation; wait for it explicitly."""
    end = time.monotonic() + timeout_s
    while len(sink.reports) < n and time.monotonic() < end:
        time.sleep(0.01)


def _runtime(tmp_path, sink: MemorySink):
    settings = Settings(endpoints=FIXTURE_ENDPOINTS, poller=PollerConfig(enabled=False))
    return build_runtime(
        settings,
        llm=FakeLLM(lambda _m: final([])),
        transport=FixtureTransport(),
        sinks=[sink],
        trace_dir=tmp_path,
    )


def test_alertmanager_webhook_is_accepted_with_start_time(tmp_path) -> None:
    sink = MemorySink()
    body = {
        "version": "4",
        "status": "firing",
        "receiver": "incident-agent",
        "alerts": [_am_alert("SmarthrStatefulSetUnavailable")],
    }
    with TestClient(create_app(_runtime(tmp_path, sink))) as client:
        res = client.post("/alert", json=body)
        assert res.status_code == 202
        assert res.json()["results"][0]["status"] == "accepted"
        _wait_reports(sink, 1)
    assert len(sink.reports) == 1
    assert sink.reports[0].alert.activeAt == "2026-12-01T22:00:00.123Z"  # from startsAt


def test_resolved_alerts_are_ignored(tmp_path) -> None:
    sink = MemorySink()
    body = {
        "status": "resolved",
        "alerts": [
            _am_alert("SmarthrStatefulSetUnavailable", status="resolved"),
            _am_alert("SmarthrPodOOMKilled", app="smarthr-employee"),
        ],
    }
    with TestClient(create_app(_runtime(tmp_path, sink))) as client:
        results = client.post("/alert", json=body).json()["results"]
        assert [r["status"] for r in results] == ["ignored_resolved", "accepted"]
        assert 'reason="resolved"' in client.get("/metrics").text
        _wait_reports(sink, 1)
    assert [r.alert.alertname for r in sink.reports] == ["SmarthrPodOOMKilled"]


def test_only_resolved_means_no_investigation(tmp_path) -> None:
    sink = MemorySink()
    body = {"alerts": [_am_alert("SmarthrStatefulSetUnavailable", status="resolved")]}
    with TestClient(create_app(_runtime(tmp_path, sink))) as client:
        res = client.post("/alert", json=body)
        assert res.status_code == 202
        assert res.json()["results"][0]["status"] == "ignored_resolved"
    assert sink.reports == []
