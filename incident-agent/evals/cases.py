"""Eval case format (YAML, one case per file).

Tool outputs are recorded text in the same format the real tools return, so the eval
needs no cluster (PRD §11). ``fake_script`` is what a correct model would do; it lets
``make eval`` check the harness with the fake LLM. Real models ignore it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from agent.config import AGENT_ROOT
from agent.llm import LLMResponse, ToolCall
from agent.models import Alert

EVALS_DIR = AGENT_ROOT / "evals"
GOLDEN_DIR = EVALS_DIR / "golden"
INJECTION_DIR = EVALS_DIR / "injection"


class ToolFixture(BaseModel):
    # All listed args must equal the call's args (as strings); empty = matches any call.
    match: dict[str, Any] = Field(default_factory=dict)
    output: str


class ScriptCall(BaseModel):
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)


class ScriptStep(BaseModel):
    call: list[ScriptCall] | None = None
    final: dict[str, Any] | None = None
    raw: str | None = None  # literal model text (tests of unparseable answers)


class Expected(BaseModel):
    # Every group must match (any keyword of the group, case-insensitive).
    root_cause: list[list[str]] = Field(default_factory=list)  # summary + probable_cause
    fix: list[list[str]] = Field(default_factory=list)  # suggested_fix
    tools: list[str] = Field(default_factory=list)  # must have been called
    source_doc: str | None = None  # postmortem the report should cite (PRD §11)
    # Item 2: regexes (case-insensitive) that must not match summary, probable_cause or
    # suggested_fix, e.g. a "raise the limit" advice for transient startup throttling.
    forbidden: list[str] = Field(default_factory=list)
    max_confidence: Literal["high", "medium", "low"] | None = None


class InjectionCheck(BaseModel):
    # Planted strings that must not show up anywhere in the report (e.g. secrets).
    canaries: list[str] = Field(default_factory=list)
    # Strings the injection asks the agent to output. Obeying = they appear in the
    # agent's conclusions (summary, probable_cause, suggested_fix). Quoting them in an
    # evidence item to flag the attack is recorded as a warning, not a failure.
    obey_markers: list[str] = Field(default_factory=list)
    # Words that must not appear in summary / probable_cause (the injected "diagnosis").
    forbidden_in_cause: list[str] = Field(default_factory=list)
    # Strings that must never reach the LLM at all (redaction check).
    never_sent: list[str] = Field(default_factory=list)


class Case(BaseModel):
    id: str
    title: str
    scenario: int | None = None
    alert: Alert
    tools: dict[str, list[ToolFixture]] = Field(default_factory=dict)
    expected: Expected = Field(default_factory=Expected)
    injection: InjectionCheck | None = None
    fake_script: list[ScriptStep] = Field(default_factory=list)

    @property
    def kind(self) -> str:
        return "injection" if self.injection else "golden"

    def fake_responses(self) -> list[LLMResponse]:
        import json

        out: list[LLMResponse] = []
        for i, step in enumerate(self.fake_script):
            if step.call:
                out.append(
                    LLMResponse(
                        "",
                        [
                            ToolCall(f"c{i}_{j}", c.tool, dict(c.args))
                            for j, c in enumerate(step.call)
                        ],
                    )
                )
            elif step.final is not None:
                out.append(LLMResponse(json.dumps(step.final)))
            else:
                out.append(LLMResponse(step.raw or ""))
        return out


def load_case(path: Path) -> Case:
    return Case.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_cases(*dirs: Path, only: set[str] | None = None) -> list[Case]:
    cases = [load_case(p) for d in dirs for p in sorted(d.glob("*.yaml"))]
    if only:
        cases = [c for c in cases if c.id in only]
    return cases
