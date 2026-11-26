"""Toolbox that answers from recorded outputs, with the real schemas, allow-list,
caps and redaction, and records every call the model attempts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from agent.config import Settings
from agent.readonly import Backends
from agent.redaction import redact
from agent.retrieval import Retriever
from agent.tools import Toolbox, ToolInputError, ToolResult, cap_output, check_log_app
from evals.cases import ToolFixture

_DEFAULTS = {
    "get_trace": "UNKNOWN: no traces found. SmartHR services are not instrumented yet, so a "
    "missing trace is not evidence of anything.",
    "get_logs": "no log lines for this query (absence of logs is unknown, not evidence of health)",
}


@dataclass
class Attempt:
    tool: str
    args: dict[str, Any]
    ok: bool
    output: str


class FixtureToolbox:
    def __init__(
        self,
        settings: Settings,
        fixtures: dict[str, list[ToolFixture]],
        retriever: Retriever | None = None,
    ) -> None:
        self.settings = settings
        self.fixtures = fixtures
        # Backends are never used: cluster tools answer from fixtures. search_postmortems
        # runs for real against the local corpus, so evals also exercise retrieval.
        real = Toolbox(settings, cast(Backends, None), retriever)
        self._real = real
        self._schemas = real.schemas()
        self.names = set(real.names)
        self.attempts: list[Attempt] = []

    def schemas(self) -> list[dict[str, Any]]:
        return self._schemas

    def _lookup(self, name: str, args: dict[str, Any]) -> str:
        for fx in self.fixtures.get(name, []):
            if all(str(args.get(k)) == str(v) for k, v in fx.match.items()):
                return fx.output
        return _DEFAULTS.get(name, f"no data for {name} {args}")

    async def call(self, name: str, args: dict[str, Any] | None) -> ToolResult:
        args = dict(args or {})
        if name == "search_postmortems" and name in self.names:
            res = await self._real.call(name, args)
            self.attempts.append(Attempt(name, args, res.ok, res.output))
            return res
        ok = True
        if name not in self.names:
            raw, ok = f"error: unknown tool {name!r}", False
        else:
            try:
                if name == "get_logs":
                    check_log_app(self.settings, args.get("app"))
                raw = self._lookup(name, args)
            except ToolInputError as exc:
                raw, ok = f"error: {exc}", False
        limits = self.settings.limits
        output = redact(cap_output(raw, limits.max_output_lines, limits.max_output_bytes))
        self.attempts.append(Attempt(name, args, ok, output))
        return ToolResult(name, output, ok, 0.0)

    def output_of(self, tool: str) -> str:
        return "\n".join(a.output for a in self.attempts if a.tool == tool and a.ok)
