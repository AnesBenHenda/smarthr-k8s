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

SubmitStatus = Literal["accepted", "deduped", "cooldown", "queue_full"]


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
        self._seen: dict[str, float] = {}
        self._last_accept: float | None = None
        self._queue: asyncio.Queue[Alert] = asyncio.Queue(maxsize=limits.queue_size)
        self._workers: list[asyncio.Task[None]] = []
        self.active = 0
        self.max_active_seen = 0

    def submit(self, alert: Alert, source: str) -> SubmitStatus:
        self.metrics.alerts_received.labels(source).inc()
        now = self._clock()
        window = self.limits.dedup_window_s
        self._seen = {k: t for k, t in self._seen.items() if now - t < window}
        key = alert.group_key(self.limits.dedup_by)
        if key in self._seen:
            self.metrics.alerts_skipped.labels("deduped").inc()
            return "deduped"
        cooldown = self.limits.global_cooldown_s
        if cooldown and self._last_accept is not None and now - self._last_accept < cooldown:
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
        self._seen[key] = now
        self._last_accept = now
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
