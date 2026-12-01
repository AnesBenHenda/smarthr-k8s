"""Read-only investigation tools (PRD §5.2).

Every tool:
- talks to the cluster only through the GET-only clients in ``readonly.py``;
- is pinned to the `dev` namespace and validates names before building any query;
- returns plain text that is size-capped (FR-6) and redacted (FR-8) before the LLM sees it.

The LLM never writes raw LogQL: ``get_logs`` builds the query itself so the log
allow-list cannot be bypassed.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import httpx

from agent.config import Settings
from agent.readonly import Backends
from agent.redaction import redact
from agent.retrieval import Retriever

_NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
_TRACE_ID_RE = re.compile(r"^[0-9a-f]{16,32}$")
_LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")
# Workload name from a pod name: StatefulSet ordinal, or Deployment ReplicaSet + pod hash.
_STS_POD_RE = re.compile(r"^(.+)-\d+$")
_DEPLOY_POD_RE = re.compile(r"^(.+)-[a-z0-9]{5,10}-[a-z0-9]{5}$")
# kube-state-metrics v2.13 series, checked live on 2026-11-28 (labels deployment/statefulset).
_REPLICA_METRICS = {
    "kube_deployment_spec_replicas": "desired",
    "kube_deployment_status_replicas_available": "ready",
    "kube_statefulset_replicas": "desired",
    "kube_statefulset_status_replicas_ready": "ready",
}

# D-48a: series and labels that exist in this cluster, each checked on the live Prometheus
# on 2026-11-28 (kube-prometheus-stack 65.5.1, KSM 2.13, ingress-nginx). Scenarios 6 and 7
# showed the model guessing names and getting "no series".
PROMQL_CHEATSHEET = """Verified series (namespace="dev"; container = app minus "smarthr-"):
- ingress-nginx: nginx_ingress_controller_requests{namespace="dev",service="smarthr-<app>",status}
  and nginx_ingress_controller_request_duration_seconds_bucket{...,le}. Labels: service,
  status, method, path, ingress. Series reset when the controller restarts and only come
  back with traffic: "no series" means no traffic, not an error.
  5xx ratio: sum by (service) (rate(nginx_ingress_controller_requests{namespace="dev",
  status=~"5.."}[5m])) / sum by (service) (rate(nginx_ingress_controller_requests{
  namespace="dev"}[5m]))
  p95: histogram_quantile(0.95, sum by (le, service) (rate(
  nginx_ingress_controller_request_duration_seconds_bucket{namespace="dev"}[5m])))
- cAdvisor (always filter container!=""): container_cpu_cfs_throttled_periods_total,
  container_cpu_cfs_periods_total, container_cpu_usage_seconds_total,
  container_memory_working_set_bytes; labels namespace, pod, container.
  Throttle ratio: sum by (pod) (rate(container_cpu_cfs_throttled_periods_total{
  namespace="dev",container="<c>"}[5m])) / sum by (pod) (rate(
  container_cpu_cfs_periods_total{namespace="dev",container="<c>"}[5m]))
- kube-state-metrics: kube_pod_container_resource_requests and
  kube_pod_container_resource_limits{container,resource="cpu"|"memory"},
  kube_pod_container_status_restarts_total,
  kube_pod_container_status_last_terminated_reason{reason}, kube_pod_container_status_
  waiting_reason{reason} (only while waiting), kube_pod_container_status_ready,
  kube_pod_labels{label_app}, kube_deployment_spec_replicas{deployment},
  kube_statefulset_replicas{statefulset}; exporters: redis_up, pg_up."""

ToolFunc = Callable[[dict[str, Any]], Awaitable[str]]

# Item 2 (incident mails 2026-11-28): a pod that just started is often CPU-throttled
# while it boots; that is not a limit that is too low. Thresholds for the notes below.
STARTUP_WINDOW_S = 600  # "started less than 10 minutes ago"
USAGE_FAR_BELOW = 0.25  # usage < 25 % of the CPU limit while throttled
USAGE_AT_LIMIT = 0.80  # usage >= 80 % of the CPU limit: the limit is the bottleneck
# Scenario 7 rerun (2026-12-01): a 2-minute-old pod at 47 % average usage was throttled in
# 100 % of periods; 5-minute average usage hides that. A throttle ratio this high means the
# limit binds whatever the pod's age or average usage.
THROTTLE_BINDING = 0.90
TRANSIENT_NOTE = (
    "likely transient startup throttling (do not raise the limit unless pods that have "
    "been up longer are throttled too)"
)


def _parse_time(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None


def _age(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 3600:
        return f"{s // 60}m" if s >= 60 else f"{s}s"
    if s < 86400:
        return f"{s // 3600}h{(s % 3600) // 60:02d}m"
    return f"{s // 86400}d{(s % 86400) // 3600}h"


def _cpu_cores(quantity: Any) -> float | None:
    """Kubernetes CPU quantity ("250m", "1", "0.5") in cores."""
    text = str(quantity or "").strip()
    try:
        return float(text[:-1]) / 1000 if text.endswith("m") else float(text)
    except ValueError:
        return None


def _millicores(cores: float) -> str:
    return f"{cores * 1000:.2g}m" if cores < 0.01 else f"{cores * 1000:.0f}m"


class ToolInputError(ValueError):
    """Invalid or disallowed tool arguments; the message is shown to the LLM."""


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    func: ToolFunc

    def schema(self) -> dict[str, Any]:
        """OpenAI-style function spec (also accepted by Ollama /api/chat)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolResult:
    name: str
    output: str
    ok: bool
    latency_s: float


class ToolProvider(Protocol):
    """What the investigation loop needs: the real ``Toolbox`` or the evals' fixture box."""

    def schemas(self) -> list[dict[str, Any]]: ...

    async def call(self, name: str, args: dict[str, Any] | None) -> ToolResult: ...


def check_log_app(settings: Settings, app: Any) -> str:
    """D-24 allow-list, shared by the real and the fixture toolbox."""
    cfg = settings.logs
    name = _check_name(app, "app")
    if name in cfg.excluded_apps or name not in cfg.allowed_apps:
        raise ToolInputError(
            f"logs for {name} are not on the allow-list (policy, not a failure); "
            "use pod status, events or metrics instead"
        )
    return name


def _check_name(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _NAME_RE.match(value):
        raise ToolInputError(f"invalid {field}: must be a Kubernetes object name")
    return value


def _int_arg(args: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    raw = args.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ToolInputError(f"{key} must be an integer") from exc
    return max(lo, min(hi, value))


def _logql_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def cap_output(text: str, max_lines: int, max_bytes: int) -> str:
    lines = text.splitlines()
    if len(lines) > max_lines:
        dropped = len(lines) - max_lines
        lines = lines[:max_lines] + [f"... [truncated {dropped} more lines]"]
    out = "\n".join(lines)
    raw = out.encode("utf-8")
    if len(raw) > max_bytes:
        out = raw[:max_bytes].decode("utf-8", errors="ignore") + "\n... [truncated to size cap]"
    return out


async def _get_json(client: httpx.AsyncClient, path: str, **params: Any) -> Any:
    resp = await client.get(path, params=params or None)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


class Toolbox:
    def __init__(
        self,
        settings: Settings,
        backends: Backends,
        retriever: Retriever | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.settings = settings
        self._now = now
        self.backends = backends
        self.retriever = retriever
        self.ns = settings.namespace
        self._specs: dict[str, ToolSpec] = {s.name: s for s in self._build_specs()}

    # ------------------------------------------------------------------ public

    @property
    def names(self) -> list[str]:
        return list(self._specs)

    def schemas(self) -> list[dict[str, Any]]:
        return [s.schema() for s in self._specs.values()]

    async def call(self, name: str, args: dict[str, Any] | None) -> ToolResult:
        start = time.monotonic()
        spec = self._specs.get(name)
        if spec is None:
            return ToolResult(name, f"error: unknown tool {name!r}", False, 0.0)
        limits = self.settings.limits
        try:
            raw = await asyncio.wait_for(spec.func(dict(args or {})), limits.tool_timeout_s)
            ok = True
        except ToolInputError as exc:
            raw, ok = f"error: {exc}", False
        except TimeoutError:
            raw, ok = f"error: {name} timed out after {limits.tool_timeout_s:.0f}s", False
        except httpx.HTTPError as exc:
            raw, ok = f"error: backend request failed ({type(exc).__name__})", False
        output = redact(cap_output(raw, limits.max_output_lines, limits.max_output_bytes))
        return ToolResult(name, output, ok, time.monotonic() - start)

    # ------------------------------------------------------------------ tools

    async def query_prometheus(self, args: dict[str, Any]) -> str:
        query = args.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 1000:
            raise ToolInputError("query must be a non-empty PromQL string (max 1000 chars)")
        minutes = args.get("minutes")
        client = self.backends.prometheus
        if minutes in (None, 0, "0", ""):
            data = await _get_json(client, "/api/v1/query", query=query)
            return self._format_prom(query, data, ranged=False)
        mins = _int_arg(args, "minutes", 30, 1, 180)
        end = time.time()
        step = max(15, mins * 60 // 30)
        data = await _get_json(
            client,
            "/api/v1/query_range",
            query=query,
            start=end - mins * 60,
            end=end,
            step=step,
        )
        return self._format_prom(query, data, ranged=True)

    @staticmethod
    def _format_prom(query: str, data: Any, *, ranged: bool) -> str:
        if not data or data.get("status") != "success":
            err = (data or {}).get("error", "no data")
            return f"query failed: {err}"
        result = data["data"]["result"]
        if not result:
            return f"no series for: {query}"
        out = [f"{len(result)} series for: {query}"]
        for series in result[:20]:
            labels = ",".join(
                f"{k}={v}" for k, v in sorted(series["metric"].items()) if k != "__name__"
            )
            if ranged:
                values = [float(v) for _, v in series.get("values", [])]
                if not values:
                    continue
                out.append(
                    f"{{{labels}}} last={values[-1]:.4g} min={min(values):.4g} "
                    f"max={max(values):.4g} points={len(values)}"
                )
            else:
                out.append(f"{{{labels}}} value={float(series['value'][1]):.4g}")
        if len(result) > 20:
            out.append(f"... {len(result) - 20} more series")
        return "\n".join(out)

    async def _pods(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        client = self.backends.kubernetes
        base = f"/api/v1/namespaces/{self.ns}/pods"
        if args.get("pod"):
            pod = _check_name(args["pod"], "pod")
            item = await _get_json(client, f"{base}/{pod}")
            return [item] if item else []
        if args.get("app"):
            app = _check_name(args["app"], "app")
            data = await _get_json(client, base, labelSelector=f"app={app}")
            return (data or {}).get("items", [])
        raise ToolInputError("give either pod or app")

    async def _workload_replicas(self, args: dict[str, Any]) -> str:
        """Desired vs ready replicas from kube-state-metrics when no pod exists (D-47).

        No pods can mean a crash, a scheduling problem or a scale-down to 0; only the
        desired count tells them apart, and the agent has no RBAC on workloads.
        """
        names: set[str] = set()
        if args.get("app"):
            names.add(_check_name(args["app"], "app"))
        if args.get("pod"):
            pod = _check_name(args["pod"], "pod")
            for pattern in (_STS_POD_RE, _DEPLOY_POD_RE):
                m = pattern.match(pod)
                if m:
                    names.add(m.group(1))
        if not names:
            return ""
        # Names match _NAME_RE ([-a-z0-9.]), so "." is the only regex metacharacter;
        # it is escaped for the regex (\.) inside a PromQL string (\\.).
        regex = "|".join(sorted(n.replace(".", "\\\\.") for n in names))
        metrics = "|".join(_REPLICA_METRICS)
        query = " or ".join(
            f'{{__name__=~"{metrics}",namespace="{self.ns}",{kind}=~"{regex}"}}'
            for kind in ("deployment", "statefulset")
        )
        try:
            data = await _get_json(self.backends.prometheus, "/api/v1/query", query=query)
        except httpx.HTTPError:
            return "workload replicas: unknown (Prometheus query failed)"
        series = ((data or {}).get("data") or {}).get("result") or []
        found: dict[tuple[str, str], dict[str, float]] = {}
        for s in series:
            m = s.get("metric", {})
            kind = "statefulset" if m.get("statefulset") else "deployment"
            key = (kind, m.get(kind, ""))
            found.setdefault(key, {})[_REPLICA_METRICS[m.get("__name__", "")]] = float(
                s["value"][1]
            )
        if not found:
            wanted = ", ".join(sorted(names))
            return f"workload replicas: no deployment or statefulset named {wanted} in metrics"

        def fmt(value: float | None) -> str:
            return "unknown" if value is None else f"{value:g}"

        out = []
        for (kind, name), v in sorted(found.items()):
            desired, ready = v.get("desired"), v.get("ready")
            line = (
                f"workload {kind}/{name}: desired_replicas={fmt(desired)} "
                f"ready_replicas={fmt(ready)}"
            )
            if desired == 0:
                line += " (spec scaled to 0: no pods are expected)"
            out.append(line)
        return "\n".join(out)

    async def _container_series(self, query: str) -> dict[tuple[str, str], float] | None:
        """Instant query -> value per (pod, container); None when the query fails."""
        try:
            data = await _get_json(self.backends.prometheus, "/api/v1/query", query=query)
        except httpx.HTTPError:
            return None
        out: dict[tuple[str, str], float] = {}
        for series in ((data or {}).get("data") or {}).get("result") or []:
            m = series.get("metric", {})
            try:
                value = float(series["value"][1])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if value == value:  # drop NaN (0/0: no periods yet)
                out[(m.get("pod", ""), m.get("container", ""))] = value
        return out

    async def _cpu_metrics(
        self, pods: list[dict[str, Any]]
    ) -> tuple[dict[tuple[str, str], float] | None, dict[tuple[str, str], float] | None]:
        """(CPU usage in cores, throttled-period ratio), both 5 min, per (pod, container).

        Only for pods with a CPU limit: both are read against it (item 2, scenario 7).
        None for a metric whose query fails.
        """
        names = [
            p["metadata"]["name"]
            for p in pods
            if any(
                (c.get("resources", {}).get("limits") or {}).get("cpu")
                for c in p.get("spec", {}).get("containers", [])
            )
        ]
        if not names:
            return {}, {}
        regex = "|".join(sorted(n.replace(".", "\\\\.") for n in names))
        sel = f'namespace="{self.ns}",pod=~"{regex}",container!=""'
        usage = await self._container_series(
            f"sum by (pod, container) (rate(container_cpu_usage_seconds_total{{{sel}}}[5m]))"
        )
        throttled = await self._container_series(
            "sum by (pod, container) (rate(container_cpu_cfs_throttled_periods_total{"
            f"{sel}}}[5m])) / sum by (pod, container) (rate(container_cpu_cfs_periods_total{{"
            f"{sel}}}[5m]))"
        )
        return usage, throttled

    async def get_pod_status(self, args: dict[str, Any]) -> str:
        pods = await self._pods(args)
        if not pods:
            msg = f"no pods found in namespace {self.ns} for {args}"
            workload = await self._workload_replicas(args)
            return f"{msg}\n{workload}" if workload else msg
        now = self._now()
        usage, throttled = await self._cpu_metrics(pods[:10])
        out: list[str] = []
        for pod in pods[:10]:
            meta, status, spec = pod["metadata"], pod.get("status", {}), pod.get("spec", {})
            started = _parse_time(status.get("startTime"))
            age = (
                f" started={status['startTime']} age={_age((now - started).total_seconds())}"
                if started
                else " started=unknown"
            )
            out.append(
                f"pod {meta['name']} app={meta.get('labels', {}).get('app', '')} "
                f"phase={status.get('phase')}{age}"
            )
            limits = {
                c["name"]: c.get("resources", {}).get("limits", {})
                for c in spec.get("containers", [])
            }
            for cs in status.get("containerStatuses", []):
                state = cs.get("state", {})
                last = cs.get("lastState", {}).get("terminated") or {}
                current = next(iter(state), "unknown")
                reason = (state.get(current) or {}).get("reason", "")
                line = (
                    f"  container {cs['name']} ready={cs.get('ready')} "
                    f"restarts={cs.get('restartCount', 0)} state={current}"
                    + (f"({reason})" if reason else "")
                )
                # Restart or start time of the running container (a restart resets it).
                since_raw = (state.get("running") or {}).get("startedAt")
                since = _parse_time(since_raw) or started
                up_s = (now - since).total_seconds() if since else None
                if since_raw and up_s is not None:
                    line += f" running_since={since_raw} ({_age(up_s)})"
                if last:
                    line += (
                        f" last_terminated={last.get('reason')} exit={last.get('exitCode')}"
                        f" at={last.get('finishedAt')}"
                    )
                cpu_limit = _cpu_cores((limits.get(cs["name"]) or {}).get("cpu"))
                if limits.get(cs["name"]):
                    line += f" limits={json.dumps(limits[cs['name']], sort_keys=True)}"
                ratio = None
                if cpu_limit:
                    used = None if usage is None else usage.get((meta["name"], cs["name"]))
                    if used is None:
                        line += " cpu_usage_5m=unknown"
                    else:
                        ratio = used / cpu_limit
                        line += (
                            f" cpu_usage_5m={_millicores(used)} ({ratio:.0%} of limit "
                            f"{_millicores(cpu_limit)})"
                        )
                thr = None
                if cpu_limit:
                    thr = None if throttled is None else throttled.get((meta["name"], cs["name"]))
                    line += " throttled_5m=unknown" if thr is None else f" throttled_5m={thr:.0%}"
                line += f" image={cs.get('image', '')}"
                out.append(line)
                note = self._cpu_note(current, up_s, ratio, thr)
                if note:
                    out.append(f"    note: {note}")
            for cond in status.get("conditions", []):
                if cond.get("status") != "True":
                    out.append(
                        f"  condition {cond['type']}=False reason={cond.get('reason', '')} "
                        f"{cond.get('message', '')}".rstrip()
                    )
        return "\n".join(out)

    @staticmethod
    def _cpu_note(
        state: str, up_s: float | None, ratio: float | None, throttled: float | None = None
    ) -> str:
        """How to read CPU throttling for this container, from its throttle ratio, usage and age."""
        if state != "running" or (ratio is None and up_s is None and throttled is None):
            return ""
        if throttled is not None and throttled >= THROTTLE_BINDING:
            return (
                f"CPU throttled in {throttled:.0%} of periods (any pod age): "
                "the limit is likely too low"
            )
        if ratio is not None and ratio >= USAGE_AT_LIMIT:
            return "CPU usage is at the limit: if it is throttled, the limit is likely too low"
        young = up_s is not None and up_s < STARTUP_WINDOW_S
        if young:
            return (
                f"container started {_age(up_s or 0)} ago (< 10 min): CPU throttling now is "
                + TRANSIENT_NOTE
            )
        if ratio is not None and ratio < USAGE_FAR_BELOW:
            return "CPU usage is far below the limit: CPU throttling now is " + TRANSIENT_NOTE
        return ""

    async def get_pod_events(self, args: dict[str, Any]) -> str:
        pod = _check_name(args["pod"], "pod") if args.get("pod") else None
        app = _check_name(args["app"], "app") if args.get("app") else None
        if not pod and not app:
            raise ToolInputError("give either pod or app")
        data = await _get_json(
            self.backends.kubernetes, f"/api/v1/namespaces/{self.ns}/events", limit=500
        )
        items = (data or {}).get("items", [])

        def matches(ev: dict[str, Any]) -> bool:
            name = ev.get("involvedObject", {}).get("name", "")
            if pod:
                return name == pod
            return name == app or name.startswith(f"{app}-")

        def when(ev: dict[str, Any]) -> str:
            return ev.get("lastTimestamp") or ev.get("eventTime") or ""

        matched = [e for e in items if matches(e)]
        current = await self._pods({"pod": pod} if pod else {"app": app})
        kept = self._current_generation(matched, current, app or "")
        dropped = len(matched) - len(kept)
        events = sorted(kept, key=when, reverse=True)[:20]
        if not events:
            note = (
                f"; {dropped} older events from pods that no longer exist dropped"
                if dropped
                else ""
            )
            return f"no events in {self.ns} for {pod or app} (events expire after ~1h{note})"
        lines = [
            f"{when(e)} {e.get('type')} {e.get('reason')} "
            f"{e['involvedObject'].get('kind')}/{e['involvedObject'].get('name')} "
            f"x{e.get('count', 1)}: {e.get('message', '').strip()}"
            for e in events
        ]
        if dropped:
            lines.append(
                f"({dropped} events from pods/ReplicaSets that no longer exist or from "
                "before the current rollout were dropped)"
            )
        return "\n".join(lines)

    @staticmethod
    def _current_generation(
        events: list[dict[str, Any]], pods: list[dict[str, Any]], app: str
    ) -> list[dict[str, Any]]:
        """D-48b: keep events of the current pod generation only.

        - Pod events: the pod must exist now; matched by UID when both sides have one,
          so a StatefulSet pod that reused its name does not bring back old events.
        - ReplicaSet events: only ReplicaSets that own a current pod.
        - Workload events (Deployment/StatefulSet named like the app): only from the
          oldest current pod's creation onwards (that rollout), with a 2 minute margin.
        - No current pods (crash, scale to 0): nothing is dropped; the deletion and
          scaling events are the evidence.
        """
        if not pods:
            return events
        uids = {p["metadata"].get("uid") for p in pods} - {None}
        names = {p["metadata"]["name"] for p in pods}
        replicasets = {
            ref.get("name")
            for p in pods
            for ref in p["metadata"].get("ownerReferences", [])
            if ref.get("kind") == "ReplicaSet"
        } | {n.rsplit("-", 1)[0] for n in names if _DEPLOY_POD_RE.match(n)}
        created = [p["metadata"].get("creationTimestamp") for p in pods]
        created = [c for c in created if c]
        since = None
        if created:
            oldest = min(datetime.fromisoformat(c.replace("Z", "+00:00")) for c in created)
            since = oldest - timedelta(minutes=2)

        def keep(ev: dict[str, Any]) -> bool:
            obj = ev.get("involvedObject", {})
            kind, name, uid = obj.get("kind"), obj.get("name", ""), obj.get("uid")
            if kind == "Pod":
                if name not in names:
                    return False
                return not (uid and uids) or uid in uids
            if kind == "ReplicaSet":
                return name in replicasets
            if since is None:
                return True
            stamp = ev.get("lastTimestamp") or ev.get("eventTime") or ""
            try:
                return datetime.fromisoformat(stamp.replace("Z", "+00:00")) >= since
            except ValueError:
                return True

        return [e for e in events if keep(e)]

    async def get_logs(self, args: dict[str, Any]) -> str:
        cfg = self.settings.logs
        app = check_log_app(self.settings, args.get("app"))
        selector = f'namespace="{self.ns}", app="{app}"'
        if args.get("pod"):
            selector += f', pod="{_check_name(args["pod"], "pod")}"'
        query = "{" + selector + "}"
        if args.get("contains"):
            text = str(args["contains"])[:200]
            query += f' |= "{_logql_string(text)}"'
        level = str(args.get("level", "")).upper()
        if level:
            if level not in _LOG_LEVELS:
                raise ToolInputError(f"level must be one of {_LOG_LEVELS}")
            query += f' | json | levelname="{level}"'
        mins = _int_arg(args, "minutes", cfg.default_lookback_minutes, 1, 180)
        end = time.time_ns()
        data = await _get_json(
            self.backends.loki,
            "/loki/api/v1/query_range",
            query=query,
            start=end - mins * 60 * 1_000_000_000,
            end=end,
            limit=cfg.max_lines,
            direction="backward",
        )
        rows: list[tuple[str, str, str]] = []
        for stream in ((data or {}).get("data") or {}).get("result", []):
            pod_name = stream.get("stream", {}).get("pod", "")
            for ts, line in stream.get("values", []):
                rows.append((ts, pod_name, line))
        if not rows:
            return (
                f"no log lines for {query} in the last {mins} min "
                "(absence of logs is unknown, not evidence of health)"
            )
        rows.sort(reverse=True)
        out = [f"{len(rows)} lines for {query} (newest first):"]
        for ts, pod_name, line in rows[: cfg.max_lines]:
            stamp = datetime.fromtimestamp(int(ts) / 1e9, UTC).strftime("%H:%M:%S")
            out.append(f"{stamp} {pod_name}: {line.strip()[:400]}")
        return "\n".join(out)

    async def get_trace(self, args: dict[str, Any]) -> str:
        """Jaeger v2 query API v3 (agent-integration.md §5). Response is OTLP JSON.
        TODO(verify): field names against a real SmartHR span once services export
        traces (only the telemetrygen test traces were checked)."""
        unknown = (
            "UNKNOWN: no traces found{}. SmartHR services are not instrumented yet, so a "
            "missing trace is not evidence of anything."
        )
        client = self.backends.jaeger
        if args.get("trace_id"):
            trace_id = str(args["trace_id"]).lower()
            if not _TRACE_ID_RE.match(trace_id):
                raise ToolInputError("trace_id must be 16-32 hex characters")
            data = await _get_json(client, f"/api/v3/traces/{trace_id}")
            where = f" for trace {trace_id}"
        else:
            service = _check_name(args.get("service"), "service")
            mins = _int_arg(args, "minutes", 15, 1, 120)
            now = datetime.now(UTC)
            data = await _get_json(
                client,
                "/api/v3/traces",
                **{
                    "query.service_name": service,
                    "query.start_time_min": (now - timedelta(minutes=mins)).isoformat(),
                    "query.start_time_max": now.isoformat(),
                    "query.search_depth": 20,
                },
            )
            where = f" for service {service} in the last {mins} min"
        spans = _otlp_spans(data)
        if not spans:
            return unknown.format(where)
        traces = {s["trace_id"] for s in spans}
        errors = sorted((s for s in spans if s["error"]), key=lambda s: s["start"])
        out = [f"{len(traces)} traces, {len(spans)} spans{where}; {len(errors)} error spans"]
        if errors:
            first = errors[0]
            out.append(
                f"first failing span: {first['service']} '{first['name']}' "
                f"trace={first['trace_id']} {first['duration_ms']:.0f}ms {first['message']}"
            )
        slowest = sorted(spans, key=lambda s: s["duration_ms"], reverse=True)[:5]
        out += [
            f"slow span: {s['service']} '{s['name']}' {s['duration_ms']:.0f}ms "
            f"trace={s['trace_id']}"
            for s in slowest
        ]
        return "\n".join(out)

    async def search_postmortems(self, args: dict[str, Any]) -> str:
        if self.retriever is None:
            raise ToolInputError("postmortem search is disabled")
        query = args.get("query")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ToolInputError("query must be a non-empty string (max 500 chars)")
        cfg = self.settings.retrieval
        k = _int_arg(args, "k", cfg.top_k, 1, 5)
        hits = self.retriever.search(query, k)
        if not hits:
            return (
                f"no past incident above the relevance threshold (index {self.retriever.version}). "
                "This is not evidence about the current incident."
            )

        def clip(text: str) -> str:
            flat = " ".join(text.split())
            return (
                flat if len(flat) <= cfg.max_section_chars else flat[: cfg.max_section_chars] + "…"
            )

        out = [
            f"{len(hits)} similar past incidents (index {self.retriever.version}); hints only, "
            "not evidence about the current incident:"
        ]
        for h in hits:
            out += [
                f"- {h.doc_id} (score {h.score}, matched {h.section}): {h.title}",
                f"  cause: {clip(h.cause)}",
                f"  fix: {clip(h.fix)}",
            ]
        return "\n".join(out)

    # ------------------------------------------------------------------ specs

    def _build_specs(self) -> list[ToolSpec]:
        pod_or_app = {
            "type": "object",
            "properties": {
                "pod": {"type": "string", "description": "exact pod name in namespace dev"},
                "app": {"type": "string", "description": "value of the pod label app"},
            },
        }
        return [
            ToolSpec(
                "query_prometheus",
                "Run a read-only PromQL query against Prometheus. Without `minutes` it is an "
                "instant query; with `minutes` it returns last/min/max over that window.\n"
                + PROMQL_CHEATSHEET,
                {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "PromQL expression"},
                        "minutes": {"type": "integer", "description": "range window, 1-180"},
                    },
                    "required": ["query"],
                },
                self.query_prometheus,
            ),
            ToolSpec(
                "get_pod_status",
                "Pod phase, readiness, restart counts, current waiting reason, last "
                "termination reason (e.g. OOMKilled), resource limits and image.",
                pod_or_app,
                self.get_pod_status,
            ),
            ToolSpec(
                "get_pod_events",
                "Recent Kubernetes events (probe failures, image pulls, kills, scheduling) "
                "for a pod, or for an app's pods/workloads.",
                pod_or_app,
                self.get_pod_events,
            ),
            ToolSpec(
                "get_logs",
                "Recent log lines for an allowed app (newest first). Logs of document, "
                "employee and recruitment services are not available by policy.",
                {
                    "type": "object",
                    "properties": {
                        "app": {"type": "string", "description": "pod label app"},
                        "pod": {"type": "string", "description": "optional exact pod name"},
                        "contains": {"type": "string", "description": "optional substring"},
                        "level": {"type": "string", "enum": list(_LOG_LEVELS)},
                        "minutes": {"type": "integer", "description": "lookback, 1-180"},
                    },
                    "required": ["app"],
                },
                self.get_logs,
            ),
            ToolSpec(
                "get_trace",
                "Find failing or slow spans in Jaeger for a service, or fetch one trace by "
                "id. Returns UNKNOWN when no traces exist.",
                {
                    "type": "object",
                    "properties": {
                        "service": {"type": "string", "description": "OTEL service name"},
                        "trace_id": {"type": "string"},
                        "minutes": {"type": "integer", "description": "lookback, 1-120"},
                    },
                },
                self.get_trace,
            ),
            *(
                [
                    ToolSpec(
                        "search_postmortems",
                        "Search past SmartHR incident postmortems (BM25 keyword search). Use "
                        "the alert name plus the concrete symptoms you found. Returns file "
                        "names with cause and fix; cite file names in `postmortems`.",
                        {
                            "type": "object",
                            "properties": {
                                "query": {"type": "string", "description": "symptoms"},
                                "k": {"type": "integer", "description": "results, 1-5"},
                            },
                            "required": ["query"],
                        },
                        self.search_postmortems,
                    )
                ]
                if self.retriever is not None
                else []
            ),
        ]


def _otlp_spans(data: Any) -> list[dict[str, Any]]:
    """Flatten an OTLP JSON TracesData payload (``{"result": {"resourceSpans": ...}}``)."""
    if not isinstance(data, dict):
        return []
    result = data.get("result", data)
    spans: list[dict[str, Any]] = []
    for rs in (result or {}).get("resourceSpans", []) or []:
        service = ""
        for attr in rs.get("resource", {}).get("attributes", []):
            if attr.get("key") == "service.name":
                service = attr.get("value", {}).get("stringValue", "")
        for ss in rs.get("scopeSpans", []) or []:
            for sp in ss.get("spans", []) or []:
                status = sp.get("status", {}) or {}
                code = status.get("code")
                start = int(sp.get("startTimeUnixNano", 0) or 0)
                end = int(sp.get("endTimeUnixNano", 0) or 0)
                spans.append(
                    {
                        "service": service,
                        "name": sp.get("name", ""),
                        "trace_id": sp.get("traceId", ""),
                        "start": start,
                        "duration_ms": max(0, end - start) / 1e6,
                        "error": code in (2, "STATUS_CODE_ERROR"),
                        "message": status.get("message", ""),
                    }
                )
    return spans
