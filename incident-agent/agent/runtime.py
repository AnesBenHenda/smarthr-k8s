"""Wires settings into a running agent: backends, LLM, toolbox, investigator, dispatcher."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx

from agent.config import Settings
from agent.dispatcher import Dispatcher
from agent.investigator import Investigator
from agent.llm import LLM, build_llm
from agent.metrics import AgentMetrics
from agent.poller import AlertPoller
from agent.readonly import Backends, build_backends
from agent.retrieval import BM25Retriever, Retriever
from agent.sinks import ConsoleSink, FileSink, Sink
from agent.tools import Toolbox
from agent.tracing import JsonlTracer, Tracer


@dataclass
class Runtime:
    settings: Settings
    backends: Backends
    metrics: AgentMetrics
    investigator: Investigator
    dispatcher: Dispatcher
    poller: AlertPoller

    async def aclose(self) -> None:
        await self.dispatcher.stop()
        await self.backends.aclose()


def default_sinks(settings: Settings) -> list[Sink]:
    sinks: list[Sink] = [FileSink(settings.resolve(settings.output.report_dir))]
    if settings.output.console:
        sinks.insert(0, ConsoleSink())
    return sinks


def build_retriever(settings: Settings) -> Retriever | None:
    cfg = settings.retrieval
    if not cfg.enabled:
        return None
    return BM25Retriever.from_dir(settings.resolve(cfg.corpus_dir), min_score=cfg.min_score)


def build_runtime(
    settings: Settings,
    *,
    llm: LLM | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    sinks: Sequence[Sink] | None = None,
    trace_dir: Path | None = None,
    system_prompt: str | None = None,
) -> Runtime:
    metrics = AgentMetrics()
    backends = build_backends(
        settings.endpoints, timeout=settings.limits.tool_timeout_s, transport=transport
    )
    traces = trace_dir or settings.resolve(settings.output.trace_dir)

    def tracer_factory(incident_id: str) -> Tracer:
        return JsonlTracer(incident_id, traces)

    investigator = Investigator(
        settings,
        llm or build_llm(settings.llm),
        Toolbox(settings, backends, build_retriever(settings)),
        default_sinks(settings) if sinks is None else sinks,
        metrics,
        tracer_factory,
        system_prompt=system_prompt,
    )
    dispatcher = Dispatcher(investigator.investigate, settings.limits, metrics)
    poller = AlertPoller(
        backends.prometheus,
        dispatcher,
        namespace=settings.namespace,
        prefix=settings.poller.alert_prefix,
        interval_s=settings.poller.interval_s,
    )
    return Runtime(settings, backends, metrics, investigator, dispatcher, poller)
