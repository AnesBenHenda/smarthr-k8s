# Incident agent image (Phase 4). Non-root uid 1000, runs with a read-only root
# filesystem; /tmp is an emptyDir in the pod (reports, traces).
# Base pinned by tag and digest (local image checked 2026-11-27: Python 3.12.13, Debian trixie).
FROM python:3.12.13-slim-trixie@sha256:229a2c5bfa27522db7815ea81f9bed70af17ccb9de9fc7ad142b1877b5830d36

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# requirements.txt is exported from uv.lock with hashes (make requirements).
COPY requirements.txt .
RUN pip install --no-deps --require-hashes -r requirements.txt \
    && useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin agent

COPY agent/ agent/
COPY prompts/ prompts/
COPY corpus/ corpus/
COPY config/ config/

USER 1000:1000
EXPOSE 8000
ENTRYPOINT ["python", "-m", "agent.app"]
CMD ["--config", "/etc/agent/settings.yaml"]
