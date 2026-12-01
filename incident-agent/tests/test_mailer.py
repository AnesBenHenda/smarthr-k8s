"""Email sink (D-49): no network. A fake sender or a mocked smtplib.SMTP only."""

from __future__ import annotations

import logging
from email.message import EmailMessage

import pytest
from prometheus_client import CollectorRegistry

from agent import mailer
from agent.config import OutputConfig, Settings
from agent.mailer import EmailSink, MailConfig, body_for, build_message, subject_for
from agent.models import Alert, Evidence, Report
from agent.runtime import default_sinks

CFG = MailConfig(
    host="smtp.example.org",
    port=587,
    user="user@example.org",
    password="not-a-real-password",  # noqa: S106
    mail_from="user@example.org",
    mail_to="user@example.org",
)
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.c2lnbmF0dXJlLXZhbHVl"


def report(name: str = "SmarthrPodOOMKilled", app: str = "smarthr-employee", **kw) -> Report:
    fields = {
        "status": "complete",
        "summary": "Pod was OOMKilled.",
        "probable_cause": "Memory limit 10Mi too low.",
        "confidence": "high",
        "evidence": [Evidence(tool="get_pod_status", finding="exit 137 OOMKilled")],
        "suggested_fix": "Raise the memory limit in values-dev.yaml.",
        "postmortems": ["pm-001.md"],
        "tool_calls": 3,
        "duration_s": 12.5,
    }
    fields.update(kw)
    alert = Alert(labels={"alertname": name, "namespace": "dev", "app": app, "pod": "p1"})
    return Report(alert=alert, **fields)


class FakeSender:
    def __init__(self, fail_times: int = 0) -> None:
        self.sent: list[EmailMessage] = []
        self.fail_times = fail_times
        self.calls = 0

    def __call__(self, msg: EmailMessage, cfg: MailConfig) -> None:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise ConnectionRefusedError("smtp down")
        self.sent.append(msg)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def sink(sender: FakeSender, **kw) -> tuple[EmailSink, CollectorRegistry]:
    reg = CollectorRegistry()
    kw.setdefault("sleep", lambda _s: None)
    return EmailSink(CFG, reg, sender=sender, **kw), reg


def value(reg: CollectorRegistry, name: str, labels: dict | None = None) -> float:
    return reg.get_sample_value(name, labels or {}) or 0.0


def test_header_injection_is_stripped() -> None:
    evil = "SmarthrX\r\nBcc: attacker@example.com\r\nX-Evil: 1"
    r = report(name=evil, app="app\nSubject: pwned x")
    subject = subject_for(r)
    assert "\r" not in subject and "\n" not in subject and " " not in subject
    msg = build_message(r, CFG)
    assert msg["Bcc"] is None and msg["X-Evil"] is None
    assert msg["To"] == CFG.mail_to
    assert subject.startswith("[SmartHR dev] SmarthrX")
    assert "attacker@example.com" not in subject  # redacted too
    assert len(msg.get_all("Subject")) == 1


def test_subject_format() -> None:
    assert subject_for(report()) == "[SmartHR dev] SmarthrPodOOMKilled smarthr-employee: high"


def test_body_redacts_email_and_jwt() -> None:
    r = report(
        summary=f"login by someone@example.com with token {JWT}",
        evidence=[Evidence(tool="get_logs", finding=f"Authorization: Bearer {JWT}")],
    )
    body = body_for(r)
    assert "someone@example.com" not in body and JWT not in body
    assert "<EMAIL>" in body and "<JWT>" in body or "Bearer <TOKEN>" in body


def test_body_content_and_llm_fallback_note() -> None:
    body = body_for(report())
    for part in (
        "Summary",
        "Probable cause",
        "Evidence",
        "- get_pod_status: exit 137",
        "Suggested fix",
        "pm-001.md",
        "12.5 s, 3 tool calls",
        "Confidence: high",
    ):
        assert part in body
    assert "LLM was unavailable" not in body
    fallback = body_for(report(status="llm_unavailable", confidence="low"))
    assert "LLM was unavailable" in fallback and "raw-alert fallback" in fallback


def test_sends_once_and_counts() -> None:
    sender = FakeSender()
    s, reg = sink(sender)
    s.emit(report())
    assert s.flush()
    assert len(sender.sent) == 1
    assert value(reg, "agent_mail_sent_total") == 1


def test_failure_retries_then_drops_without_raising(caplog: pytest.LogCaptureFixture) -> None:
    sender = FakeSender(fail_times=10)
    sleeps: list[float] = []
    s, reg = sink(sender, sleep=sleeps.append)
    with caplog.at_level(logging.WARNING):
        s.emit(report())  # must not raise
        assert s.flush()
    assert sender.calls == 3 and sleeps == [2.0, 4.0]
    assert value(reg, "agent_mail_failed_total") == 1
    assert value(reg, "agent_mail_sent_total") == 0
    assert CFG.password not in caplog.text and CFG.user not in caplog.text


def test_retry_succeeds() -> None:
    sender = FakeSender(fail_times=2)
    s, reg = sink(sender)
    s.emit(report())
    assert s.flush()
    assert value(reg, "agent_mail_sent_total") == 1 and value(reg, "agent_mail_failed_total") == 0


def test_window_cap_per_alert_and_app() -> None:
    clock = Clock()
    sender = FakeSender()
    s, reg = sink(sender, clock=clock)
    s.emit(report())
    s.emit(report())  # same (alertname, app) inside 10 min
    s.emit(report(app="smarthr-auth"))  # other app: allowed
    clock.t = 601
    s.emit(report())  # window passed
    assert s.flush()
    assert len(sender.sent) == 3
    assert value(reg, "agent_mail_skipped_total", {"reason": "window"}) == 1


def test_daily_cap_and_reset() -> None:
    day = ["2026-11-28"]
    sender = FakeSender()
    s, reg = sink(sender, daily_cap=2, today=lambda: day[0])
    for i in range(4):
        s.emit(report(app=f"app-{i}"))
    day[0] = "2026-11-29"
    s.emit(report(app="app-new"))
    assert s.flush()
    assert len(sender.sent) == 3
    assert value(reg, "agent_mail_skipped_total", {"reason": "daily_cap"}) == 2


def test_smtp_uses_starttls_and_login(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            calls.append(f"connect {host}:{port} t={timeout}")

        def __enter__(self) -> FakeSMTP:
            return self

        def __exit__(self, *a: object) -> None:
            calls.append("quit")

        def starttls(self, context: object) -> None:
            calls.append("starttls")

        def login(self, user: str, password: str) -> None:
            calls.append("login")

        def send_message(self, msg: EmailMessage) -> None:
            calls.append("send")

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    mailer.smtp_send(build_message(report(), CFG), CFG)
    assert calls == ["connect smtp.example.org:587 t=20.0", "starttls", "login", "send", "quit"]


def test_config_from_env_reports_missing_names_only() -> None:
    cfg, missing = MailConfig.from_env({"SMTP_HOST": "h", "SMTP_PASSWORD": "abcd efgh"})
    assert cfg is None and "MAIL_TO" in missing and "SMTP_PASSWORD" not in missing
    full = {k: "user@example.org" for k in mailer.ENV_KEYS} | {
        "SMTP_HOST": "smtp.example.org",
        "SMTP_PORT": "587",
        "SMTP_PASSWORD": "ab cd",
    }
    cfg, missing = MailConfig.from_env(full)
    assert cfg is not None and cfg.password == "abcd" and missing == []
    assert "abcd" not in repr(cfg) and "user@example.org" not in repr(cfg)


def test_runtime_adds_email_sink_only_with_full_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    settings = Settings(output=OutputConfig(console=False, report_dir=str(tmp_path), email=True))
    for k in mailer.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    assert not any(isinstance(s, EmailSink) for s in default_sinks(settings))
    for k in mailer.ENV_KEYS:
        monkeypatch.setenv(k, "587" if k == "SMTP_PORT" else "user@example.org")
    assert any(isinstance(s, EmailSink) for s in default_sinks(settings))
    off = Settings(output=OutputConfig(console=False, report_dir=str(tmp_path)))
    assert not any(isinstance(s, EmailSink) for s in default_sinks(off))


async def test_mail_failure_does_not_break_investigation(settings, toolbox) -> None:
    """A dead SMTP server: the run still finishes and the other sinks still get it."""
    from agent.investigator import Investigator
    from agent.llm import FakeLLM
    from agent.metrics import AgentMetrics
    from agent.sinks import MemorySink
    from agent.tracing import MemoryTracer

    from .conftest import call, final

    sender = FakeSender(fail_times=10)
    email, reg = sink(sender)
    memory = MemorySink()
    llm = FakeLLM(
        [
            call("get_pod_status", app="smarthr-employee"),
            final([{"tool": "get_pod_status", "finding": "OOMKilled"}]),
        ]
    )
    inv = Investigator(settings, llm, toolbox, [email, memory], AgentMetrics(), MemoryTracer)  # type: ignore[arg-type]
    rep = await inv.investigate(report().alert)
    assert rep.status == "complete"
    assert len(memory.reports) == 1
    assert email.flush()
    assert value(reg, "agent_mail_failed_total") == 1


def test_mailer_never_talks_to_the_cluster() -> None:
    """The only outbound channel in mailer.py is smtplib; no HTTP client, no k8s access."""
    import ast

    from agent.config import AGENT_ROOT

    tree = ast.parse((AGENT_ROOT / "agent" / "mailer.py").read_text(encoding="utf-8"))
    modules = {
        alias.name if isinstance(node, ast.Import) else node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    assert not modules & {"httpx", "agent.readonly", "kubernetes", "requests", "urllib.request"}
    assert "smtplib" in modules


# --- item 3 (incident mails 2026-11-28): one mail per incident group ------------------


def test_lower_tier_alert_of_same_app_is_not_mailed(caplog: pytest.LogCaptureFixture) -> None:
    clock = Clock()
    sender = FakeSender()
    s, reg = sink(sender, clock=clock)
    s.emit(report("SmarthrPodNotReady", app="smarthr-auth"))  # tier 3
    clock.t = 120
    with caplog.at_level(logging.INFO, logger="agent.mailer"):
        s.emit(report("SmarthrCPUThrottling", app="smarthr-auth"))  # tier 1, same window
    assert s.flush()
    assert [m["Subject"].split()[2] for m in sender.sent] == ["SmarthrPodNotReady"]
    assert value(reg, "agent_mail_skipped_total", {"reason": "group"}) == 1
    assert "SmarthrCPUThrottling" in caplog.text and "SmarthrPodNotReady" in caplog.text
    assert "report file kept" in caplog.text


def test_same_tier_other_alert_of_same_app_is_not_mailed() -> None:
    clock = Clock()
    sender = FakeSender()
    s, reg = sink(sender, clock=clock)
    s.emit(report("SmarthrHighErrorRate", app="smarthr-operations"))
    clock.t = 60
    s.emit(report("SmarthrCPUThrottling", app="smarthr-operations"))
    assert s.flush()
    assert len(sender.sent) == 1
    assert value(reg, "agent_mail_skipped_total", {"reason": "group"}) == 1


def test_higher_tier_alert_later_gets_its_own_mail() -> None:
    clock = Clock()
    sender = FakeSender()
    s, reg = sink(sender, clock=clock)
    s.emit(report("SmarthrHighLatency", app="smarthr-auth"))  # tier 1 first
    clock.t = 200
    s.emit(report("SmarthrPodNotReady", app="smarthr-auth"))  # tier 3 later (D-46)
    clock.t = 300
    s.emit(report("SmarthrCPUThrottling", app="smarthr-auth"))  # tier 1 again: folded
    assert s.flush()
    assert [m["Subject"].split()[2] for m in sender.sent] == [
        "SmarthrHighLatency",
        "SmarthrPodNotReady",
    ]
    assert value(reg, "agent_mail_sent_total") == 2
    assert value(reg, "agent_mail_skipped_total", {"reason": "group"}) == 1


def test_group_window_expires_and_other_apps_are_independent() -> None:
    clock = Clock()
    sender = FakeSender()
    s, _ = sink(sender, clock=clock)
    s.emit(report("SmarthrPodNotReady", app="smarthr-auth"))
    s.emit(report("SmarthrCPUThrottling", app="smarthr-employee"))  # other app
    clock.t = 601
    s.emit(report("SmarthrCPUThrottling", app="smarthr-auth"))  # window passed
    assert s.flush()
    assert len(sender.sent) == 3


def test_group_skip_keeps_daily_counter_and_report_file(tmp_path) -> None:
    from agent.sinks import FileSink

    sender = FakeSender()
    s, reg = sink(sender, daily_cap=2)
    files = FileSink(tmp_path)
    for r in [
        report("SmarthrPodNotReady", app="smarthr-auth"),
        report("SmarthrCPUThrottling", app="smarthr-auth"),  # folded: no mail, no count
        report("SmarthrPodOOMKilled", app="smarthr-employee"),
        report("SmarthrPodOOMKilled", app="smarthr-redis"),  # over the daily cap
    ]:
        files.emit(r)
        s.emit(r)
    assert s.flush()
    assert len(sender.sent) == 2
    assert value(reg, "agent_mail_skipped_total", {"reason": "group"}) == 1
    assert value(reg, "agent_mail_skipped_total", {"reason": "daily_cap"}) == 1
    assert len(list(tmp_path.glob("*.md"))) == 4  # every report file is written
