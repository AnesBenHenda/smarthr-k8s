"""Wires settings into a running agent: backends, LLM, toolbox, investigator, dispatcher."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx

from agent.config import Settings
from agent.dispatcher import Dispatcher
from agent.investigator import Investigator
from agent.llm import LLM, build_llm
from agent.mailer import EmailSink, MailConfig
from agent.metrics import AgentMetrics
from agent.poller import AlertPoller
from agent.readonly import Backends, build_backends
from agent.retrieval import BM25Retriever, Retriever
from agent.sinks import ConsoleSink, FileSink, Sink
from agent.tools import Toolbox
from agent.tracing import JsonlTracer, Tracer

log = logging.getLogger(__name__)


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


def default_sinks(settings: Settings, metrics: AgentMetrics | None = None) -> list[Sink]:
    out = settings.output
    sinks: list[Sink] = [FileSink(settings.resolve(out.report_dir))]
    if out.console:
        sinks.insert(0, ConsoleSink())
    if out.email:
        cfg, missing = MailConfig.from_env()
        if cfg is None:
            log.warning("email sink off: missing env %s", ", ".join(missing))
        else:
            registry = (metrics or AgentMetrics()).registry
            sinks.append(
                EmailSink(cfg, registry, daily_cap=out.email_daily_cap, window_s=out.email_window_s)
            )
            log.info("email sink on (%s:%d)", cfg.host, cfg.port)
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
        default_sinks(settings, metrics) if sinks is None else sinks,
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
