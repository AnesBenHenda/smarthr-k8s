import pytest

from agent.redaction import redact, redact_obj

SECRET_CASES = [
    ("login failed for jane.doe@example.com", "jane.doe@example.com", "<EMAIL>"),
    (
        "DATABASE_URL=postgresql://smarthr:s3cr3t@smarthr-postgres:5432/smarthr",
        "s3cr3t",
        "<DB_URL>",
    ),
    ("cache at redis://smarthr-redis:6379/0", "redis://smarthr-redis", "<DB_URL>"),
    (
        "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9P",
        "eyJhbGciOiJIUzI1NiJ9",
        "<JWT>",
    ),
    ("Authorization: Bearer abcdefghijklmnop1234", "abcdefghijklmnop1234", "<"),
    ("key sk-or-v1-0123456789abcdef0123456789abcdef", "0123456789abcdef0123", "<API_KEY>"),
    ("vault hvs.CAESIJlU9JMYEhOPYv4igdhm9PnZDrabcd", "CAESIJlU9JMYEhOPYv4", "<VAULT_TOKEN>"),
    ("pat ghp_abcdefghijklmnopqrstuvwxyz0123456789", "ghp_abcdefghij", "<GH_TOKEN>"),
    ('{"password": "hunter2", "x": 1}', "hunter2", "<REDACTED>"),
    ("JWT_SECRET=supersecretvalue", "supersecretvalue", "<REDACTED>"),
    ("request 3f2b8c1e-9a4d-4e6f-8b2a-1c3d5e7f9a0b done", "3f2b8c1e", "<UUID>"),
    ('{"employee_id": 48213}', "48213", "<ID>"),
    ("user_id=77 logged in", "=77", "<ID>"),
    ("GET /api/employees/48213/documents 200", "48213", "<ID>"),
    ("call +216 98 123 456 now", "98 123 456", "<PHONE>"),
]


@pytest.mark.parametrize(("text", "secret", "marker"), SECRET_CASES)
def test_secret_is_removed(text: str, secret: str, marker: str) -> None:
    out = redact(text)
    assert secret not in out
    assert marker in out


@pytest.mark.parametrize(
    "text",
    [
        "pod smarthr-auth-5d46579d68-5lp4p restarts=6 last_terminated=OOMKilled exit=137",
        "2026-11-26T14:02:11Z Warning BackOff x14",
        "{namespace=dev,pod=smarthr-employee-85f7bf468d-kjtg2} last=5.02e+07 max=5.02e+07",
        'limits={"cpu": "200m", "memory": "48Mi"}',
        "nginx_ingress_controller_requests status=503 value=0.42",
    ],
)
def test_operational_text_survives(text: str) -> None:
    assert redact(text) == text


def test_redact_obj_nested() -> None:
    data = {"a": ["mail bob@corp.io"], "b": {"c": "password=x1"}, "n": 3}
    out = redact_obj(data)
    assert out == {"a": ["mail <EMAIL>"], "b": {"c": "password=<REDACTED>"}, "n": 3}
