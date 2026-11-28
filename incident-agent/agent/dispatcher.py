"""Dedup, bounded queue and concurrency limit in front of the investigator (FR-3, FR-4)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from agent.config import LimitsConfig
from agent.metrics import AgentMetrics
from agent.models import Alert

log = logging.getLogger(__name__)


def _detail(alert: Alert) -> str:
    ann = alert.annotations
    text = " ".join((ann.get("description") or ann.get("summary") or "").split())
    return f"{alert.alertname} ({alert.state}): {text[:300]}".rstrip(": ")


SubmitStatus = Literal["accepted", "escalated", "deduped", "cooldown", "queue_full"]


class Dispatcher:
    def __init__(
        self,
        investigate: Callable[[Alert], Awaitable[Any]],
        limits: LimitsConfig,
        metrics: AgentMetrics,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._investigate = investigate
        self.limits = limits
        self.metrics = metrics
        self._clock = clock
        # group key -> (time accepted, priority of the investigated alert)
        self._seen: dict[str, tuple[float, int]] = {}
        self._last_accept: float | None = None
        self._queue: asyncio.Queue[Alert] = asyncio.Queue(maxsize=limits.queue_size)
        self._workers: list[asyncio.Task[None]] = []
        self.active = 0
        self.max_active_seen = 0

    def submit_batch(
        self, alerts: list[Alert], source: str, context: list[Alert] | None = None
    ) -> dict[str, SubmitStatus]:
        """Submit alerts seen together, most specific first per app (D-46).

        Each alert gets the other alerts of the same app as context: names in
        ``related`` and "<name> (<state>): <description>" in ``related_details``
        (D-48c). ``context`` adds alerts that are only pending, so a same-tier alert
        that fires a minute later (CPU throttling next to 5xx) is still seen.
        """
        by_app: dict[str, list[Alert]] = {}
        for a in [*alerts, *(context or [])]:
            by_app.setdefault(a.group_key("app"), []).append(a)
        for group in by_app.values():
            for a in group:
                others = {o.alertname: o for o in group if o.alertname != a.alertname}
                a.related = sorted(others)
                a.related_details = [_detail(others[n]) for n in a.related]
        ordered = sorted(alerts, key=lambda a: -a.priority)  # stable: keeps Prometheus order
        return {a.dedup_key: self.submit(a, source) for a in ordered}

    def submit(self, alert: Alert, source: str) -> SubmitStatus:
        self.metrics.alerts_received.labels(source).inc()
        now = self._clock()
        window = self.limits.dedup_window_s
        self._seen = {k: v for k, v in self._seen.items() if now - v[0] < window}
        key = alert.group_key(self.limits.dedup_by)
        escalation = False
        if key in self._seen:
            if alert.priority <= self._seen[key][1]:
                self.metrics.alerts_skipped.labels("deduped").inc()
                return "deduped"
            # D-46: a more specific alert for an already investigated group. It skips
            # the global cooldown (bounded: at most one run per priority tier per group
            # and dedup window) so the real cause is not reported 5 minutes late.
            escalation = True
        cooldown = self.limits.global_cooldown_s
        if (
            not escalation
            and cooldown
            and self._last_accept is not None
            and now - self._last_accept < cooldown
        ):
            # Not marked as seen: still firing after the cooldown -> investigated then.
            self.metrics.alerts_skipped.labels("cooldown").inc()
            return "cooldown"
        try:
            self._queue.put_nowait(alert)
        except asyncio.QueueFull:
            # Counted and logged, never silently dropped (FR-4). Not marked as seen, so
            # the poller retries it on the next cycle.
            self.metrics.alerts_skipped.labels("queue_full").inc()
            log.warning("queue full, alert %s not queued", key)
            return "queue_full"
        self._seen[key] = (now, alert.priority)
        self._last_accept = now
        if escalation:
            log.info("escalated %s: %s outranks the earlier alert", key, alert.alertname)
            return "escalated"
        return "accepted"

    async def _worker(self) -> None:
        while True:
            alert = await self._queue.get()
            self.active += 1
            self.max_active_seen = max(self.max_active_seen, self.active)
            try:
                await self._investigate(alert)
            except Exception:
                log.exception("investigation failed for %s", alert.dedup_key)
            finally:
                self.active -= 1
                self._queue.task_done()

    def start(self) -> None:
        if not self._workers:
            self._workers = [
                asyncio.create_task(self._worker(), name=f"investigator-{i}")
                for i in range(self.limits.max_concurrent_runs)
            ]

    async def join(self) -> None:
        await self._queue.join()

    async def stop(self) -> None:
        for task in self._workers:
            task.cancel()
        for task in self._workers:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._workers = []
