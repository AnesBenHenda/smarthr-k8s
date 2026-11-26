"""Recorded HTTP fixtures: a fake cluster for tests and ``make demo`` (no network).

A fixture file is JSON: {"routes": [{"host": "...", "path": "...", "json": {...}}]}.
Requests are matched on host + path (query string ignored); unknown routes return 404.
Every request is recorded so tests can assert nothing but GET was sent.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx

from agent.config import AGENT_ROOT, EndpointsConfig

FIXTURE_DIR = AGENT_ROOT / "fixtures" / "http"

FIXTURE_ENDPOINTS = EndpointsConfig(
    prometheus_url="http://prometheus.fixture",
    loki_url="http://loki.fixture",
    jaeger_url="http://jaeger.fixture",
    kubernetes_url="http://kubernetes.fixture",
    kubernetes_token_file=None,
    kubernetes_ca_file=None,
)


class FixtureTransport(httpx.AsyncBaseTransport):
    def __init__(self, routes: list[dict[str, Any]] | None = None) -> None:
        self.routes: dict[tuple[str, str], Any] = {}
        self.requests: list[httpx.Request] = []
        for r in routes or []:
            self.add(r["host"], r["path"], r.get("json"), r.get("status", 200))

    def add(self, host: str, path: str, body: Any, status: int = 200) -> None:
        self.routes[(host, path)] = (status, body)

    @classmethod
    def from_file(cls, path: Path) -> FixtureTransport:
        return cls(json.loads(path.read_text(encoding="utf-8"))["routes"])

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        hit = self.routes.get((request.url.host, request.url.path))
        if hit is None:
            return httpx.Response(404, json={"error": "no fixture"})
        status, body = hit
        return httpx.Response(status, json=body)
