"""FastAPI entry point: POST /alert (manual/demo intake), GET /healthz, GET /metrics.

The poller runs as a background task when ``poller.enabled`` is true.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Body, FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import ValidationError

from agent.config import AGENT_ROOT, load_local_env, load_settings
from agent.models import Alert
from agent.runtime import Runtime


def create_app(runtime: Runtime) -> FastAPI:
    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        runtime.dispatcher.start()
        poll_task = (
            asyncio.create_task(runtime.poller.run(), name="alert-poller")
            if runtime.settings.poller.enabled
            else None
        )
        try:
            yield
        finally:
            if poll_task:
                poll_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await poll_task
            await runtime.aclose()

    app = FastAPI(title="smarthr-incident-agent", lifespan=lifespan)

    @app.post("/alert", status_code=202)
    async def post_alert(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:  # noqa: B008
        # Accepts one Prometheus alert, or an envelope {"alerts": [...]} (D-16). The
        # Alertmanager webhook (D-56) sends that envelope too; its alerts carry `status`
        # and `startsAt` (used as activeAt), and `resolved` ones are never investigated.
        raw = payload.get("alerts") if isinstance(payload.get("alerts"), list) else [payload]
        raw = [
            {**a, "activeAt": a["startsAt"]}
            if isinstance(a, dict) and a.get("startsAt") and not a.get("activeAt")
            else a
            for a in raw
        ]
        try:
            alerts = [Alert.model_validate(a) for a in raw]
        except ValidationError as exc:
            raise HTTPException(422, "invalid alert payload") from exc
        resolved = [isinstance(r, dict) and r.get("status") == "resolved" for r in raw]
        in_ns = [
            a
            for a, gone in zip(alerts, resolved, strict=True)
            if a.namespace == runtime.settings.namespace and not gone
        ]
        statuses: dict[str, str] = dict(runtime.dispatcher.submit_batch(in_ns, "api"))
        results = []
        for alert, gone in zip(alerts, resolved, strict=True):
            if gone:
                runtime.metrics.alerts_skipped.labels("resolved").inc()
                status = "ignored_resolved"
            elif alert.namespace != runtime.settings.namespace:
                runtime.metrics.alerts_skipped.labels("namespace").inc()
                status = "rejected_namespace"
            else:
                status = statuses[alert.dedup_key]
            results.append({"alertname": alert.alertname, "key": alert.dedup_key, "status": status})
        return {"results": results}

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/metrics")
    async def metrics() -> PlainTextResponse:
        return PlainTextResponse(
            generate_latest(runtime.metrics.registry), media_type=CONTENT_TYPE_LATEST
        )

    return app


def main() -> None:
    import uvicorn

    from agent.runtime import build_runtime

    parser = argparse.ArgumentParser(description="SmartHR incident agent")
    parser.add_argument("--config", help="settings YAML (default: $AGENT_CONFIG)")
    parser.add_argument("--env-file", default=str(AGENT_ROOT / "agent.local.env"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    keys = load_local_env(args.env_file)
    if keys:
        logging.info("loaded env keys from local env file: %s", ", ".join(keys))  # names only
    settings = load_settings(args.config)
    runtime = build_runtime(settings)
    uvicorn.run(create_app(runtime), host=settings.server.host, port=settings.server.port)


if __name__ == "__main__":
    main()
