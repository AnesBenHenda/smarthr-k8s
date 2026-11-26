"""Report sinks behind a ``Sink`` interface (D-21): console and file."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol, TextIO

from agent.models import Report


class Sink(Protocol):
    def emit(self, report: Report) -> None: ...


class ConsoleSink:
    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream or sys.stdout

    def emit(self, report: Report) -> None:
        self.stream.write(report.to_markdown() + "\n")
        self.stream.flush()


class FileSink:
    """Writes ``<dir>/<timestamp>_<incident_id>.md`` and ``.json``."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def emit(self, report: Report) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        stamp = report.created_at.replace(":", "").replace("-", "")[:15]
        base = self.directory / f"{stamp}_{report.incident_id}"
        base.with_suffix(".md").write_text(report.to_markdown(), encoding="utf-8")
        base.with_suffix(".json").write_text(report.model_dump_json(indent=2), encoding="utf-8")


class MemorySink:
    def __init__(self) -> None:
        self.reports: list[Report] = []

    def emit(self, report: Report) -> None:
        self.reports.append(report)
