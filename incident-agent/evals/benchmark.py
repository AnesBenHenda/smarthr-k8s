"""``make benchmark``: run the eval suite once per model and compare (FR-16, FR-19).

  make benchmark MODELS=qwen3:4b                 # Ollama on the host
  make benchmark PROVIDER=openrouter MODELS=a/b:free,c/d:free

Ollama runs are refused while a kind cluster is running or MemAvailable is low (D-22):
stop the cluster first (`docker stop $(docker ps -q --filter label=io.x-k8s.kind.cluster)`)
and start it again afterwards. Fixtures need no cluster.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import subprocess  # noqa: S404 (fixed argv, read-only docker ps)
import sys
from datetime import UTC, datetime
from pathlib import Path

from agent.config import AGENT_ROOT, load_local_env, load_settings
from evals.cases import GOLDEN_DIR, INJECTION_DIR, load_cases
from evals.run import real_factory, run_suite
from evals.scorer import CaseResult, Summary, summarize

MIN_MEM_AVAILABLE_MB = 3500  # a 4B model needs ~3 GB on the host


def kind_nodes_running() -> list[str]:
    docker = shutil.which("docker")
    if not docker:
        return []
    out = subprocess.run(  # noqa: S603 (fixed argv)
        [docker, "ps", "--filter", "label=io.x-k8s.kind.cluster", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    return [n for n in out.stdout.split() if n]


def mem_available_mb(meminfo: Path = Path("/proc/meminfo")) -> int:
    for line in meminfo.read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


def guard_local_llm(force: bool = False, min_mb: int = MIN_MEM_AVAILABLE_MB) -> None:
    """D-22: no Ollama next to the running cluster on the 8 GB laptop."""
    if force:
        return
    nodes = kind_nodes_running()
    if nodes:
        raise SystemExit(
            f"refusing to run Ollama while kind nodes run: {', '.join(nodes)} (D-22). "
            "Stop the cluster first, or pass --force."
        )
    avail = mem_available_mb()
    if avail < min_mb:
        raise SystemExit(f"MemAvailable {avail} MB < {min_mb} MB needed for a local model.")


def row(model: str, s: Summary, results: list[CaseResult]) -> str:
    n = len(results) or 1
    tokens = sum(r.prompt_tokens + r.completion_tokens for r in results)
    requests = sum(r.llm_requests for r in results)
    return (
        f"| {model} | {s.accuracy:.0%} | {s.faithfulness:.0%} | {s.tool_accuracy:.0%} | "
        f"{s.retrieval_hit:.0%} | "
        f"{s.injection_pass:.0%} | {s.parse_failures} | {s.avg_tool_calls} | "
        f"{s.avg_duration_s}s | {requests / n:.1f} | {tokens // n} | "
        f"{'PASS' if s.gate_ok else 'FAIL'} |"
    )


async def main_async(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--provider", choices=["ollama", "openrouter"], default="ollama")
    p.add_argument("--models", required=True, help="comma-separated model ids")
    p.add_argument("--config", default=str(AGENT_ROOT / "config" / "local.yaml"))
    p.add_argument("--only", help="comma-separated case ids (default: all)")
    p.add_argument("--force", action="store_true", help="skip the local-LLM guard")
    args = p.parse_args(argv)
    load_local_env(AGENT_ROOT / "agent.local.env")
    if args.provider == "ollama":
        guard_local_llm(force=args.force)
    base = load_settings(args.config)
    cases = load_cases(
        GOLDEN_DIR, INJECTION_DIR, only=set(args.only.split(",")) if args.only else None
    )
    lines = [
        f"# Model benchmark ({args.provider}, {len(cases)} cases)",
        "",
        "| model | accuracy | faithfulness | tools | postmortem | injection | parse fails "
        "| avg calls "
        "| avg time | LLM req/case | tokens/case | gate |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for model in args.models.split(","):
        llm_cfg = base.llm.model_validate(
            {**base.llm.model_dump(), "provider": args.provider, "model": model}
        )
        settings = base.model_copy(update={"llm": llm_cfg})
        results = await run_suite(cases, settings, real_factory(settings))
        lines.append(row(model, summarize(results), results))
        print(lines[-1], flush=True)
    text = "\n".join(lines) + "\n"
    out = AGENT_ROOT / "out" / "evals" / f"benchmark-{datetime.now(UTC):%Y%m%dT%H%M%SZ}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text)
    print(f"written to {out}")
    return 0


def main() -> None:
    sys.exit(asyncio.run(main_async()))


if __name__ == "__main__":
    main()
