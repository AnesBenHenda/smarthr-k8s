"""Redaction applied to every tool result before it reaches the LLM (FR-8, SEC-4).

Order matters: URLs with credentials and DB URLs go first so the email pattern does not
eat `user:pass@host`, and key=value secrets go before the generic id rule.
"""

from __future__ import annotations

import re
from typing import Any

_RULES: list[tuple[re.Pattern[str], str]] = [
    # Any URL with embedded credentials: scheme://user:pass@host/...
    (re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s:/@'\"]+:[^\s@'\"]+@[^\s'\"]+"), "<DB_URL>"),
    # Database / broker URLs even without credentials.
    (
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|amqps?)://[^\s'\"]+",
            re.IGNORECASE,
        ),
        "<DB_URL>",
    ),
    # JWTs (header.payload.signature, base64url).
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"), "<JWT>"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer <TOKEN>"),
    # Provider API keys and Vault / GitHub tokens.
    (re.compile(r"\bsk-(?:or-)?(?:v1-)?[A-Za-z0-9_-]{16,}"), "<API_KEY>"),
    (re.compile(r"\bhv[sbr]\.[A-Za-z0-9_-]{20,}"), "<VAULT_TOKEN>"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), "<GH_TOKEN>"),
    # key=value / "key": "value" secrets.
    (
        re.compile(
            r"(?i)\b((?:[a-z0-9_]*_)?(?:password|passwd|pwd|secret|token|api[_-]?key|"
            r"secret[_-]?key|authorization|credentials?))(\"?'?\s*[:=]\s*\"?'?)"
            r"([^\s\"',;}]+)"
        ),
        r"\1\2<REDACTED>",
    ),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<EMAIL>"),
    # Phone numbers only in international form, so timestamps and metric values survive.
    (
        re.compile(
            r"(?<![\w.+-])\+\d{1,3}[\s.-]?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4}(?![\w.-])"
        ),
        "<PHONE>",
    ),
    (
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
        "<UUID>",
    ),
    # Numeric ids in key=value form: user_id=42, "employee_id": 1234, id: 7.
    (re.compile(r"(?i)\b([a-z_]*id)(\"?'?\s*[:=]\s*\"?'?)(\d+)\b"), r"\1\2<ID>"),
    # Numeric ids in REST paths: /employees/1234, /candidates/55/documents.
    (re.compile(r"(/[a-zA-Z_-]+/)\d{1,12}(?=[/?\s\"']|$)"), r"\1<ID>"),
]


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


def redact_obj(obj: Any) -> Any:
    """Redact every string inside a JSON-like structure."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    return obj
