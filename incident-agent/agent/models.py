"""Alert and report data models."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

Confidence = Literal["high", "medium", "low"]
ReportStatus = Literal["complete", "insufficient_evidence", "llm_unavailable", "timeout"]

# D-46: within one app group, the most specific alert is investigated first. A fault
# often raises a side-effect alert too (a restarting pod is CPU-throttled at startup),
# and with dedup_by=app the first alert would otherwise take the slot.
# 3 = names a concrete cause, 2 = workload state, 1 = symptom (rates, latency, CPU).
ALERT_PRIORITY: dict[str, int] = {
    "SmarthrPodOOMKilled": 3,
    "SmarthrImagePullBackOff": 3,
    "SmarthrPodNotReady": 3,
    "SmarthrPodRestartingTooOften": 2,
    "SmarthrDeploymentUnavailable": 2,
    "SmarthrStatefulSetUnavailable": 2,
}
DEFAULT_PRIORITY = 1


class Alert(BaseModel):
    """One alert in the shape of Prometheus ``GET /api/v1/alerts`` (D-16)."""

    labels: dict[str, str]
    annotations: dict[str, str] = Field(default_factory=dict)
    state: str = "firing"
    activeAt: str | None = None  # noqa: N815 (Prometheus field name)
    value: str | None = None
    # Set by the dispatcher, not by Prometheus: other alerts firing for the same app
    # (alertnames only), passed to the investigation as context (D-46).
    related: list[str] = Field(default_factory=list)
    # D-48c: one line per related alert, "<name> (<state>): <description>", firing or
    # pending, so a folded same-tier alert (e.g. CPU throttling) still reaches the prompt.
    related_details: list[str] = Field(default_factory=list)

    @property
    def priority(self) -> int:
        return ALERT_PRIORITY.get(self.alertname, DEFAULT_PRIORITY)

    @property
    def alertname(self) -> str:
        return self.labels.get("alertname", "")

    @property
    def namespace(self) -> str:
        return self.labels.get("namespace", "")

    @property
    def pod(self) -> str:
        return self.labels.get("pod", "")

    @property
    def app(self) -> str:
        """`app`, falling back to the workload labels (agent-integration.md §3)."""
        for key in ("app", "deployment", "statefulset", "service"):
            value = self.labels.get(key, "")
            if value:
                return value
        return ""

    @property
    def dedup_key(self) -> str:
        """FR-3 / D-15: alertname + namespace + (pod or app)."""
        return f"{self.alertname}|{self.namespace}|{self.pod or self.app}"

    def group_key(self, mode: str) -> str:
        """Dedup key for ``limits.dedup_by``: per alert (default) or per app (D-45)."""
        if mode == "app" and self.app:
            return f"app|{self.namespace}|{self.app}"
        return self.dedup_key


class Evidence(BaseModel):
    tool: str
    finding: str


class Report(BaseModel):
    incident_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))
    alert: Alert
    status: ReportStatus
    summary: str
    probable_cause: str
    confidence: Confidence
    evidence: list[Evidence] = Field(default_factory=list)
    # Evidence items the model cited from tools it never called (G2); scored by evals.
    evidence_dropped: int = 0
    suggested_fix: str = ""
    postmortems: list[str] = Field(default_factory=list)
    tool_calls: int = 0
    duration_s: float = 0.0
    model: str = ""
    note: str = ""

    def to_markdown(self) -> str:
        a = self.alert
        lines = [
            f"# {a.alertname} · {a.namespace}/{a.pod or a.app or '-'}",
            "",
            f"- Incident: `{self.incident_id}` · {self.created_at}",
            f"- Status: **{self.status}** · confidence **{self.confidence}**",
            f"- Tool calls: {self.tool_calls} · duration {self.duration_s:.1f}s · model "
            f"`{self.model or '-'}`",
            "",
            "## Summary",
            self.summary,
            "",
            "## Probable cause",
            self.probable_cause,
            "",
            "## Evidence",
        ]
        if self.evidence:
            lines += [f"- `{e.tool}`: {e.finding}" for e in self.evidence]
        else:
            lines.append("- none")
        lines += ["", "## Suggested fix", self.suggested_fix or "-"]
        if self.postmortems:
            lines += ["", "## Similar incidents", *[f"- {p}" for p in self.postmortems]]
        if self.note:
            lines += ["", "## Note", self.note]
        return "\n".join(lines) + "\n"
