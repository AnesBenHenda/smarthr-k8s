"""Alert intake by polling Prometheus ``GET /api/v1/alerts`` (FR-1, D-02).

Alertmanager is off in dev; Prometheus still evaluates rules and lists firing alerts.
"""

from __future__ import annotations

import asyncio
import logging

import httpx

from agent.dispatcher import Dispatcher
from agent.models import Alert

log = logging.getLogger(__name__)


class AlertPoller:
    def __init__(
        self,
        prometheus: httpx.AsyncClient,
        dispatcher: Dispatcher,
        *,
        namespace: str,
        prefix: str,
        interval_s: float,
    ) -> None:
        self.prometheus = prometheus
        self.dispatcher = dispatcher
        self.namespace = namespace
        self.prefix = prefix
        self.interval_s = interval_s

    async def _matching(self) -> list[Alert]:
        resp = await self.prometheus.get("/api/v1/alerts")
        resp.raise_for_status()
        raw = resp.json().get("data", {}).get("alerts", [])
        alerts = [Alert.model_validate(a) for a in raw]
        return [
            a
            for a in alerts
            if a.alertname.startswith(self.prefix) and a.namespace == self.namespace
        ]

    async def fetch(self) -> list[Alert]:
        return [a for a in await self._matching() if a.state == "firing"]

    async def poll_once(self) -> dict[str, str]:
        """Submit every matching firing alert; returns dedup_key -> submit status.

        Pending alerts are not investigated, only passed as context (D-48c).
        """
        matching = await self._matching()
        firing = [a for a in matching if a.state == "firing"]
        pending = [a for a in matching if a.state == "pending"]
        return dict(self.dispatcher.submit_batch(firing, "poller", context=pending))

    async def run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except (httpx.HTTPError, ValueError) as exc:
                log.warning("alert poll failed: %s", type(exc).__name__)
            await asyncio.sleep(self.interval_s)
