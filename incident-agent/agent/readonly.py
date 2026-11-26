"""Read-only HTTP clients for every cluster backend (G3).

Prometheus, Loki, Jaeger and the Kubernetes API are reached only through clients built
here. Their transport rejects any method other than GET before the request leaves the
process, so a bug or a prompt-injected tool call cannot write to the cluster.
The LLM client in ``llm.py`` is the only place allowed to POST, and it never talks to
the cluster.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from agent.config import EndpointsConfig

ALLOWED_METHODS = frozenset({"GET"})


class ReadOnlyViolationError(RuntimeError):
    """Raised when code tries a non-GET request against a cluster backend."""


class ReadOnlyTransport(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method.upper() not in ALLOWED_METHODS:
            raise ReadOnlyViolationError(f"blocked {request.method} {request.url} (read-only)")
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def readonly_client(
    base_url: str,
    *,
    timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
    headers: dict[str, str] | None = None,
    verify: str | bool = True,
) -> httpx.AsyncClient:
    inner = transport or httpx.AsyncHTTPTransport(verify=verify)
    return httpx.AsyncClient(
        base_url=base_url,
        transport=ReadOnlyTransport(inner),
        timeout=timeout,
        headers=headers,
    )


@dataclass
class Backends:
    prometheus: httpx.AsyncClient
    loki: httpx.AsyncClient
    jaeger: httpx.AsyncClient
    kubernetes: httpx.AsyncClient

    def all(self) -> list[httpx.AsyncClient]:
        return [self.prometheus, self.loki, self.jaeger, self.kubernetes]

    async def aclose(self) -> None:
        for client in self.all():
            await client.aclose()


def build_backends(
    endpoints: EndpointsConfig,
    *,
    timeout: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Backends:
    k8s_headers: dict[str, str] = {}
    token_file = endpoints.kubernetes_token_file
    if token_file and Path(token_file).is_file():
        k8s_headers["Authorization"] = "Bearer " + Path(token_file).read_text().strip()
    ca_file = endpoints.kubernetes_ca_file
    verify: str | bool = ca_file if ca_file and Path(ca_file).is_file() else True

    def make(
        url: str, headers: dict[str, str] | None = None, verify: str | bool = True
    ) -> httpx.AsyncClient:
        return readonly_client(
            url, timeout=timeout, transport=transport, headers=headers, verify=verify
        )

    return Backends(
        prometheus=make(endpoints.prometheus_url),
        loki=make(endpoints.loki_url),
        jaeger=make(endpoints.jaeger_url),
        kubernetes=make(endpoints.kubernetes_url, headers=k8s_headers, verify=verify),
    )
