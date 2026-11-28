"""`make mail-test`: send ONE clearly labelled test mail with the real SMTP env (D-49).

Run by a human only. Reads SMTP_*/MAIL_* from the environment, or from the git-ignored
``mail.local.env`` next to the Makefile. Prints key names and outcome, never values.
"""

from __future__ import annotations

import sys

from agent.config import AGENT_ROOT, load_local_env
from agent.mailer import MailConfig, build_message, smtp_send
from agent.models import Alert, Evidence, Report


def test_report() -> Report:
    alert = Alert(
        labels={
            "alertname": "MailTest",
            "severity": "info",
            "namespace": "dev",
            "app": "incident-agent",
        },
        activeAt="n/a",
    )
    return Report(
        alert=alert,
        status="complete",
        summary="TEST MAIL from `make mail-test`. No incident; nothing to do.",
        probable_cause="None: this checks SMTP delivery of incident reports.",
        confidence="high",
        evidence=[Evidence(tool="make mail-test", finding="sent by a human from the laptop")],
        suggested_fix="None.",
        model="none",
    )


def main() -> int:
    loaded = load_local_env(AGENT_ROOT / "mail.local.env")
    if loaded:
        print(f"loaded from mail.local.env: {', '.join(sorted(loaded))}")
    cfg, missing = MailConfig.from_env()
    if cfg is None:
        print(f"missing env: {', '.join(missing)}", file=sys.stderr)
        return 2
    msg = build_message(test_report(), cfg)
    try:
        smtp_send(msg, cfg)
    except Exception as exc:  # report the class only: SMTP replies can echo the user
        print(f"test mail FAILED: {type(exc).__name__}", file=sys.stderr)
        return 1
    print(f"test mail sent via {cfg.host}:{cfg.port}, subject: {msg['Subject']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
