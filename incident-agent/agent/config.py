"""Settings loaded from a YAML file. Secrets never live here: they come from env vars
or a git-ignored ``*.local.env`` file (see ``load_local_env``)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

AGENT_ROOT = Path(__file__).resolve().parent.parent


class LLMConfig(BaseModel):
    # "none": no LLM; every alert gets a raw-alert report (FR-15). Safe in-cluster default
    # on the 8 GB laptop, where Ollama must not run next to kind (D-22, D-36).
    provider: Literal["ollama", "openrouter", "fake", "none"] = "fake"
    base_url: str = "http://localhost:11434"
    model: str = "qwen3:4b"
    # OpenRouter only: tried in order when the primary is rate limited or unavailable.
    fallback_models: list[str] = Field(default_factory=list)
    timeout_s: float = 60.0
    temperature: float = 0.0
    # Ollama only. 0 unloads the model after each request (D-22, OLLAMA_KEEP_ALIVE=0).
    keep_alive: int | str = 0
    # Ollama only. qwen3 "thinking" output wastes tokens and time. TODO(verify) in Phase 2.
    think: bool = False
    # LLM requests per UTC day; 0 = unlimited (Q-06 default: 40 for OpenRouter).
    daily_request_cap: int = 0

    @model_validator(mode="after")
    def _free_models_only(self) -> LLMConfig:
        if self.provider == "openrouter":
            bad = [m for m in [self.model, *self.fallback_models] if not m.endswith(":free")]
            if bad:
                raise ValueError(f"OpenRouter models must be ':free' variants (G6): {bad}")
        return self


class EndpointsConfig(BaseModel):
    prometheus_url: str = "http://monitoring-prometheus.monitoring.svc:9090"
    loki_url: str = "http://loki.logging.svc:3100"
    jaeger_url: str = "http://jaeger-collector.tracing.svc:16686"
    kubernetes_url: str = "https://kubernetes.default.svc"
    kubernetes_token_file: str | None = "/var/run/secrets/kubernetes.io/serviceaccount/token"  # noqa: S105 (a path)
    kubernetes_ca_file: str | None = "/var/run/secrets/kubernetes.io/serviceaccount/ca.crt"


class LimitsConfig(BaseModel):
    max_tool_calls: int = 8
    run_timeout_s: float = 120.0
    tool_timeout_s: float = 10.0
    max_output_lines: int = 60
    max_output_bytes: int = 6000
    dedup_window_s: float = 600.0
    # "alert": one investigation per alertname + namespace + (pod or app) (FR-3).
    # "app": one per namespace + app, so OOMKilled, DeploymentUnavailable and
    # RestartingTooOften from the same fault share one investigation (free-tier budget).
    dedup_by: Literal["alert", "app"] = "alert"
    # Minimum seconds between accepted investigations; 0 = off. Alerts arriving inside it
    # are counted and retried on the next poll, not marked as seen. Lets one fault that
    # hits several services (postgres down -> 5xx everywhere) cost one investigation.
    global_cooldown_s: float = 0.0
    max_concurrent_runs: int = 2
    queue_size: int = 20


class PollerConfig(BaseModel):
    enabled: bool = True
    interval_s: float = 30.0
    alert_prefix: str = "Smarthr"


class LogsConfig(BaseModel):
    # D-24: config allow-list. Apps not listed here cannot be queried.
    allowed_apps: list[str] = Field(
        default_factory=lambda: [
            "smarthr-auth",
            "smarthr-operations",
            "smarthr-dashboard",
            "smarthr-frontend",
            "smarthr-postgres",
            "smarthr-redis",
        ]
    )
    # Listed explicitly so a later edit to allowed_apps cannot silently re-enable them.
    excluded_apps: list[str] = Field(
        default_factory=lambda: ["smarthr-document", "smarthr-employee", "smarthr-recruitment"]
    )
    default_lookback_minutes: int = 30
    max_lines: int = 50

    @model_validator(mode="after")
    def _no_overlap(self) -> LogsConfig:
        overlap = set(self.allowed_apps) & set(self.excluded_apps)
        if overlap:
            raise ValueError(f"apps both allowed and excluded: {sorted(overlap)}")
        return self


class RetrievalConfig(BaseModel):
    # D-03: BM25 over Markdown postmortems, built in process at startup.
    enabled: bool = True
    corpus_dir: str = "corpus"
    top_k: int = 3
    # BM25 score floor (FR-13). Tuned on evals/retrieval_pairs.yaml: unrelated queries
    # score <= 2.4, short real queries 3-9, full symptom queries 20+.
    # TODO(verify): re-tune with queries from the first real-model benchmark.
    min_score: float = 3.0
    max_section_chars: int = 400


class OutputConfig(BaseModel):
    console: bool = True
    report_dir: str = "out/reports"
    trace_dir: str = "out/traces"
    # D-49: email sink. Also needs every SMTP_*/MAIL_* env var (agent/mailer.py);
    # when one is missing the sink stays off and only the key names are logged.
    email: bool = False
    email_daily_cap: int = 20
    email_window_s: float = (
        600.0  # one mail per app per window; a higher-tier alert still mails (D-52)
    )


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8000


class Settings(BaseModel):
    namespace: Literal["dev"] = "dev"  # FR-5: exactly `dev`
    system_prompt_file: str = "prompts/system.md"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    endpoints: EndpointsConfig = Field(default_factory=EndpointsConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    poller: PollerConfig = Field(default_factory=PollerConfig)
    logs: LogsConfig = Field(default_factory=LogsConfig)
    retrieval: RetrievalConfig = Field(default_factory=RetrievalConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    def resolve(self, path: str) -> Path:
        p = Path(path)
        return p if p.is_absolute() else AGENT_ROOT / p

    def system_prompt(self) -> str:
        return self.resolve(self.system_prompt_file).read_text(encoding="utf-8")


def load_settings(path: str | Path | None = None) -> Settings:
    path = path or os.environ.get("AGENT_CONFIG")
    if not path:
        return Settings()
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return Settings.model_validate(data)


def load_local_env(path: str | Path) -> list[str]:
    """Load KEY=VALUE lines into os.environ (existing vars win). Returns the key names
    only, so callers can log what was loaded without ever touching the values."""
    p = Path(path)
    if not p.is_file():
        return []
    loaded: list[str] = []
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        os.environ.setdefault(key, value.strip().strip("'\""))
        loaded.append(key)
    return loaded
