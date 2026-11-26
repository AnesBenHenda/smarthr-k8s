"""Per-incident traces behind a ``Tracer`` interface (D-04: no Langfuse).

``JsonlTracer`` writes one JSON line per event to ``<trace_dir>/<incident_id>.jsonl``:
alert, each LLM request (tokens, latency), each tool call (args, output size, latency,
a short redacted excerpt) and the final report status.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Protocol


class Tracer(Protocol):
    def event(self, kind: str, **data: Any) -> None: ...

    def tool_events(self) -> list[dict[str, Any]]: ...

    def close(self) -> None: ...


class MemoryTracer:
    """Keeps events in memory; base class for the file tracer and handy in tests."""

    def __init__(self, incident_id: str) -> None:
        self.incident_id = incident_id
        self.events: list[dict[str, Any]] = []
        self._t0 = time.monotonic()

    def event(self, kind: str, **data: Any) -> None:
        record = {
            "ts": time.time(),
            "t_rel_s": round(time.monotonic() - self._t0, 3),
            "incident": self.incident_id,
            "kind": kind,
            **data,
        }
        self.events.append(record)
        self._write(record)

    def _write(self, record: dict[str, Any]) -> None:
        return None

    def tool_events(self) -> list[dict[str, Any]]:
        return [e for e in self.events if e["kind"] == "tool"]

    def close(self) -> None:
        return None


class JsonlTracer(MemoryTracer):
    def __init__(self, incident_id: str, trace_dir: Path) -> None:
        super().__init__(incident_id)
        trace_dir.mkdir(parents=True, exist_ok=True)
        self.path = trace_dir / f"{incident_id}.jsonl"
        self._fh = self.path.open("a", encoding="utf-8")

    def _write(self, record: dict[str, Any]) -> None:
        self._fh.write(json.dumps(record, default=str) + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()
