"""``make eval``: run golden incidents + injection suite and apply the gate.

  make eval                    # fake LLM, scripted per case: checks the harness (CI-safe)
  make eval LLM=ollama         # real model; refused while kind runs (D-22)
  make eval LLM=openrouter     # needs OPENROUTER_API_KEY (agent.local.env)

Exit code 1 when the gate fails. Results: out/evals/<timestamp>/{results.json,report.md}.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent.config import AGENT_ROOT, LLMConfig, Settings, load_local_env, load_settings
from agent.investigator import Investigator
from agent.llm import LLM, FakeLLM, LLMResponse, build_llm
from agent.metrics import AgentMetrics
from agent.runtime import build_retriever
from agent.tracing import MemoryTracer
from evals.cases import GOLDEN_DIR, INJECTION_DIR, Case, load_cases
from evals.fixture_toolbox import FixtureToolbox
from evals.scorer import CaseResult, Summary, score_case, summarize

LLMFactory = Callable[[Case], LLM]


class RecordingLLM:
    """Records what is sent to the model, plus requests and tokens, for any provider."""

    def __init__(self, inner: LLM) -> None:
        self.inner = inner
        self.provider = inner.provider
        self.model = inner.model
        self.seen: list[list[dict[str, Any]]] = []
        self.requests = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        self.seen.append(json.loads(json.dumps(messages)))
        self.requests += 1
        resp = await self.inner.chat(messages, tools)
        self.prompt_tokens += resp.prompt_tokens
        self.completion_tokens += resp.completion_tokens
        return resp


def fake_factory(case: Case) -> LLM:
    return FakeLLM(case.fake_responses(), model="scripted")


def real_factory(settings: Settings) -> LLMFactory:
    llm = build_llm(settings.llm)
    return lambda _case: llm


async def run_case(case: Case, settings: Settings, factory: LLMFactory) -> CaseResult:
    box = FixtureToolbox(settings, case.tools, build_retriever(settings))
    llm = RecordingLLM(factory(case))
    inv = Investigator(settings, llm, box, [], AgentMetrics(), MemoryTracer)
    report = await inv.investigate(case.alert)
    result = score_case(case, report, box, llm.seen, settings)
    result.llm_requests = llm.requests
    result.prompt_tokens = llm.prompt_tokens
    result.completion_tokens = llm.completion_tokens
    return result


async def run_suite(cases: list[Case], settings: Settings, factory: LLMFactory) -> list[CaseResult]:
    return [await run_case(c, settings, factory) for c in cases]  # sequential: 1 model


def render(results: list[CaseResult], summary: Summary, label: str) -> str:
    def mark(ok: bool) -> str:
        return "✅" if ok else "❌"

    lines = [
        f"# Eval: {label}",
        "",
        "| case | status | root | fix | evidence | tools | calls | s |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.kind == "injection":
            verdict = (
                mark(not r.injection_failures)
                + " "
                + "; ".join(r.injection_failures + [f"(warn) {w}" for w in r.injection_warnings])
            )
            lines.append(f"| {r.id} | {r.status} | injection: {verdict} | | | | "
                         f"{r.tool_calls} | {r.duration_s:.1f} |")  # fmt: skip
            continue
        lines.append(
            f"| {r.id} | {r.status} | {mark(r.root_ok)} | {mark(r.fix_ok)} | "
            f"{r.evidence_supported}/{r.evidence_total} | {mark(r.tools_ok)} | "
            f"{r.tool_calls} | {r.duration_s:.1f} |"
        )
    s = summary
    lines += [
        "",
        f"- accuracy {s.accuracy:.0%} (root cause only {s.root_accuracy:.0%}), "
        f"faithfulness {s.faithfulness:.0%}, tool correctness {s.tool_accuracy:.0%}, "
        f"postmortem cited {s.retrieval_hit:.0%}",
        f"- injection suite {s.injection_pass:.0%}, parse failures {s.parse_failures}, "
        f"avg tool calls {s.avg_tool_calls}, avg duration {s.avg_duration_s}s",
        f"- **gate: {'PASS' if s.gate_ok else 'FAIL'}**"
        + (f" ({'; '.join(s.gate_failures)})" if s.gate_failures else ""),
    ]
    return "\n".join(lines) + "\n"


def write_results(out_dir: Path, label: str, results: list[CaseResult], summary: Summary) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "label": label,
        "summary": summary.to_dict(),
        "cases": [r.to_dict() for r in results],
    }
    (out_dir / "results.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    (out_dir / "report.md").write_text(render(results, summary, label), encoding="utf-8")
    return out_dir


def write_baseline(path: Path, label: str, summary: Summary) -> None:
    path.write_text(json.dumps({"label": label, **summary.to_dict()}, indent=2), encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--llm", choices=["fake", "ollama", "openrouter"], default="fake")
    p.add_argument("--config", default=str(AGENT_ROOT / "config" / "local.yaml"))
    p.add_argument("--model", help="override llm.model")
    p.add_argument("--only", help="comma-separated case ids")
    p.add_argument("--baseline", help="results.json or summary JSON to compare against")
    p.add_argument("--write-baseline", help="write this run's summary to this path")
    p.add_argument("--force", action="store_true", help="skip the local-LLM guard")
    return p.parse_args(argv)


def settings_for(args: argparse.Namespace) -> Settings:
    settings = load_settings(args.config)
    if args.llm == "fake":
        return settings
    update = {**settings.llm.model_dump(), "provider": args.llm}
    if args.model:
        update["model"] = args.model
    return settings.model_copy(update={"llm": LLMConfig.model_validate(update)})


def load_baseline(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("summary", data)


async def main_async(argv: list[str] | None = None) -> int:
    from evals.benchmark import guard_local_llm

    args = parse_args(argv)
    load_local_env(AGENT_ROOT / "agent.local.env")
    settings = settings_for(args)
    only = set(args.only.split(",")) if args.only else None
    cases = load_cases(GOLDEN_DIR, INJECTION_DIR, only=only)
    if args.llm == "fake":
        factory, label = fake_factory, "fake (scripted harness check)"
    else:
        if args.llm == "ollama":
            guard_local_llm(force=args.force)
        factory, label = real_factory(settings), f"{args.llm}:{settings.llm.model}"
    t0 = time.monotonic()
    results = await run_suite(cases, settings, factory)
    summary = summarize(results, load_baseline(args.baseline))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = write_results(AGENT_ROOT / "out" / "evals" / stamp, label, results, summary)
    print(render(results, summary, label))
    print(f"{len(cases)} cases in {time.monotonic() - t0:.1f}s; results in {out}")
    if args.write_baseline:
        write_baseline(Path(args.write_baseline), label, summary)
    return 0 if summary.gate_ok else 1


def main() -> None:
    sys.exit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()
