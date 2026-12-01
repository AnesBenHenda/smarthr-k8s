"""Email delivery of finished reports (D-49): an ``EmailSink`` next to console and file.

- Config comes only from env (filled from the ESO Secret in the cluster): SMTP_HOST,
  SMTP_PORT, SMTP_USER, SMTP_PASSWORD, MAIL_FROM, MAIL_TO. Nothing is logged but key names.
- ``emit`` never blocks the investigation: it applies the caps and puts the message on a
  queue; a daemon thread sends it with smtplib + STARTTLS, retrying with backoff.
- Alert labels are untrusted: CR/LF and other control characters are stripped from the
  subject (no header injection), and the whole subject and body are redacted again.
- This is the only outbound write channel besides the LLM client, and it never talks to
  the cluster (tests/test_readonly.py).
"""

from __future__ import annotations

import logging
import os
import queue
import re
import smtplib
import ssl
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage

from prometheus_client import CollectorRegistry, Counter

from agent.models import Report
from agent.redaction import redact

log = logging.getLogger(__name__)

ENV_KEYS = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO")
# C0/C1 controls (CR, LF, TAB, NUL, ...) and Unicode line/paragraph separators.
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f  ]+")
_SUBJECT_MAX = 180


@dataclass(frozen=True)
class MailConfig:
    host: str
    port: int
    user: str
    password: str
    mail_from: str
    mail_to: str
    timeout_s: float = 20.0

    def __repr__(self) -> str:  # never print the password or the addresses
        return f"MailConfig(host={self.host!r}, port={self.port})"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> tuple[MailConfig | None, list[str]]:
        """Returns (config, missing key names). Config is None when anything is missing."""
        env = os.environ if env is None else env
        missing = [k for k in ENV_KEYS if not env.get(k, "").strip()]
        if missing:
            return None, missing
        try:
            port = int(env["SMTP_PORT"])
        except ValueError:
            return None, ["SMTP_PORT"]
        return (
            cls(
                host=env["SMTP_HOST"].strip(),
                port=port,
                user=env["SMTP_USER"].strip(),
                # Gmail shows app passwords in groups of 4; the spaces are not part of it.
                password="".join(env["SMTP_PASSWORD"].split()),
                mail_from=env["MAIL_FROM"].strip(),
                mail_to=env["MAIL_TO"].strip(),
            ),
            [],
        )


class MailMetrics:
    def __init__(self, registry: CollectorRegistry) -> None:
        self.sent = Counter("agent_mail_sent", "Report emails sent", registry=registry)
        self.failed = Counter(
            "agent_mail_failed", "Report emails dropped after retries", registry=registry
        )
        self.skipped = Counter(
            "agent_mail_skipped", "Report emails not sent (caps)", ["reason"], registry=registry
        )


def clean_header(value: str) -> str:
    """One line, no control characters, bounded length."""
    return _CONTROL_RE.sub(" ", value).strip()[:_SUBJECT_MAX]


def subject_for(report: Report) -> str:
    a = report.alert
    raw = f"[SmartHR dev] {a.alertname} {a.app or a.pod or '-'}: {report.confidence}"
    return clean_header(redact(clean_header(raw)))


def body_for(report: Report) -> str:
    a = report.alert
    lines = [
        f"Alert: {a.alertname} (severity {a.labels.get('severity', '-')})",
        f"Namespace/app/pod: {a.namespace} / {a.app or '-'} / {a.pod or '-'}",
        f"Alert active since: {a.activeAt or 'unknown'}",
        f"Report created: {report.created_at}  (incident {report.incident_id})",
        f"Status: {report.status}  Confidence: {report.confidence}",
        f"Investigation: {report.duration_s:.1f} s, {report.tool_calls} tool calls, "
        f"model {report.model or '-'}",
    ]
    if report.status == "llm_unavailable":
        lines.append(
            "NOTE: the LLM was unavailable; this is the raw-alert fallback, not a diagnosis."
        )
    if a.related:
        lines.append(f"Also firing for this app: {', '.join(a.related)}")
    lines += ["", "Summary", report.summary, "", "Probable cause", report.probable_cause, ""]
    lines.append("Evidence")
    lines += [f"- {e.tool}: {e.finding}" for e in report.evidence] or ["- none"]
    lines += ["", "Suggested fix", report.suggested_fix or "-", ""]
    lines.append(f"Postmortems cited: {', '.join(report.postmortems) or 'none'}")
    if report.note:
        lines.append(f"Note: {report.note}")
    lines += ["", "Read-only incident agent, SmartHR dev. Apply fixes through Git/ArgoCD."]
    # Report fields are already redacted; run it again over everything (labels included).
    return redact("\n".join(lines))


def build_message(report: Report, cfg: MailConfig) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject_for(report)
    msg["From"] = cfg.mail_from
    msg["To"] = cfg.mail_to
    msg.set_content(body_for(report))
    return msg


def smtp_send(msg: EmailMessage, cfg: MailConfig) -> None:
    """STARTTLS on the submission port (587); certificate checked against the host name."""
    with smtplib.SMTP(cfg.host, cfg.port, timeout=cfg.timeout_s) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(cfg.user, cfg.password)
        smtp.send_message(msg)


Sender = Callable[[EmailMessage, MailConfig], None]


class EmailSink:
    def __init__(
        self,
        cfg: MailConfig,
        registry: CollectorRegistry,
        *,
        daily_cap: int = 20,
        window_s: float = 600.0,
        attempts: int = 3,
        backoff_s: float = 2.0,
        sender: Sender = smtp_send,
        clock: Callable[[], float] = time.monotonic,
        today: Callable[[], str] = lambda: datetime.now(UTC).date().isoformat(),
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.cfg = cfg
        self.metrics = MailMetrics(registry)
        self.daily_cap = daily_cap
        self.window_s = window_s
        self.attempts = attempts
        self.backoff_s = backoff_s
        self._sender = sender
        self._clock = clock
        self._today = today
        self._sleep = sleep
        self._day = ""
        self._sent_today = 0
        # (namespace, app) -> (time of the last mail, its alert tier, its alertname)
        self._last: dict[tuple[str, str], tuple[float, int, str]] = {}
        self._queue: queue.Queue[EmailMessage] = queue.Queue(maxsize=50)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def emit(self, report: Report) -> None:
        """Caps, then enqueue. Never raises into the investigation, never waits on SMTP.

        Item 3 (mails 2026-11-28): one mail per incident group, i.e. per app within the
        window. A later alert of the same or a lower tier (D-46) for that app is folded
        into the earlier mail: its report file is still written by FileSink, only the
        mail is skipped and logged. A higher-tier alert later gets its own mail.
        """
        a = report.alert
        group = (a.namespace, a.app or a.pod)
        with self._lock:
            day = self._today()
            if day != self._day:
                self._day, self._sent_today = day, 0
            now = self._clock()
            last = self._last.get(group)
            if last is not None and now - last[0] < self.window_s and a.priority <= last[1]:
                if a.alertname == last[2]:
                    self.metrics.skipped.labels("window").inc()
                    return
                self.metrics.skipped.labels("group").inc()
                log.info(
                    "mail skipped for %s %s: same incident group as the %s mail sent %.0f s "
                    "ago (tier %d <= %d); report file kept (incident %s)",
                    a.alertname,
                    redact(clean_header(a.app or a.pod)),
                    last[2],
                    now - last[0],
                    a.priority,
                    last[1],
                    report.incident_id,
                )
                return
            if self._sent_today >= self.daily_cap:
                self.metrics.skipped.labels("daily_cap").inc()
                return
            try:
                self._queue.put_nowait(build_message(report, self.cfg))
            except queue.Full:
                self.metrics.skipped.labels("queue_full").inc()
                return
            self._last[group] = (now, a.priority, a.alertname)
            self._sent_today += 1
            self._ensure_worker()

    def _ensure_worker(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="email-sink", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            msg = self._queue.get()
            try:
                self._deliver(msg)
            finally:
                self._queue.task_done()

    def _deliver(self, msg: EmailMessage) -> None:
        for attempt in range(1, self.attempts + 1):
            try:
                self._sender(msg, self.cfg)
            except Exception as exc:  # smtplib, ssl and socket errors alike
                # Class name only: SMTP replies can echo the user name.
                log.warning(
                    "mail attempt %d/%d failed: %s", attempt, self.attempts, type(exc).__name__
                )
                if attempt < self.attempts:
                    self._sleep(self.backoff_s * 2 ** (attempt - 1))
                continue
            self.metrics.sent.inc()
            return
        self.metrics.failed.inc()
        log.error("mail dropped after %d attempts", self.attempts)

    def flush(self, timeout_s: float = 10.0) -> bool:
        """Wait until queued mails are processed (tests, mail-test). True if drained."""
        end = time.monotonic() + timeout_s
        while self._queue.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.01)
        return not self._queue.unfinished_tasks
