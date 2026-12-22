"""Self-check for the Grafana push: python tests/test_grafana_push.py

Fails if push_influx (used by the probe handlers and verify_state) stops
sending the text as-is with basic auth, stops retrying a failed attempt,
fails silently after the last attempt, sends empty text, or skips the push
without failing in production when its settings are missing. Runs offline
against a local fake Grafana.
"""

import asyncio
import base64
import logging
import os
import sys
from dataclasses import replace
from pathlib import Path

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.support import verify_state
from common.metrics_handler import GrafanaConfig, push_influx

TEXT = "m,provider=P,metric_type=response_time value=1 1\nm,provider=Q value=2 1"


async def main() -> None:
    received: list[tuple[str, str, str]] = []
    replies: list[int] = []

    async def grafana(request: web.Request) -> web.Response:
        received.append(
            (
                await request.text(),
                request.headers.get("Authorization", ""),
                request.headers.get("Content-Type", ""),
            )
        )
        return web.Response(status=replies.pop(0) if replies else 204)

    app = web.Application()
    app.router.add_post("/push", grafana)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    cfg = GrafanaConfig(
        current_region="test",
        url=f"http://127.0.0.1:{port}/push",
        user="12345",
        api_key="key",
        push_retries=3,
        push_retry_delay=0,
        push_timeout=2,
        metric_request_timeout=1,
    )
    try:
        await push_influx(TEXT, cfg)
        assert len(received) == 1, received
        text, auth, ctype = received[0]
        assert text == TEXT, "text must be sent unchanged"
        assert auth == "Basic " + base64.b64encode(b"12345:key").decode(), auth
        assert ctype.startswith("text/plain"), ctype

        received.clear()
        replies[:] = [500, 429]
        await push_influx(TEXT, cfg)
        assert len(received) == 3, f"expected 2 retries, got {len(received)} posts"

        received.clear()
        replies[:] = [500, 500, 500]
        try:
            await push_influx(TEXT, cfg)
        except RuntimeError as e:
            assert "HTTP 500" in str(e), e
        else:
            raise AssertionError("all attempts failed but no error was raised")
        assert len(received) == 3, received

        received.clear()
        await push_influx("", cfg)
        assert not received, "empty text must not be sent"

        no_creds = replace(cfg, api_key=None)
        os.environ.pop("VERCEL_ENV", None)
        await push_influx(TEXT, no_creds)  # local run: skipped with a warning
        os.environ["VERCEL_ENV"] = "production"
        try:
            await push_influx(TEXT, no_creds)
        except RuntimeError:
            pass
        else:
            raise AssertionError("missing settings in production must fail")
        finally:
            os.environ.pop("VERCEL_ENV", None)
        assert not received, "nothing may be sent without settings"

        shared = getattr(verify_state, "push_influx", None)
        assert shared is push_influx, "verify_state has its own push"
    finally:
        await runner.cleanup()
    print("OK: push sends text as-is, retries, fails loudly; verify_state shares it")


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)  # failed attempts log by design
    asyncio.run(main())
