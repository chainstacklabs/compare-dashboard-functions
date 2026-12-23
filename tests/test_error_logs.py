"""Self-check for error logs: python tests/test_error_logs.py

Fails if an endpoint's path, query or login, which carry the provider's API
key, reaches the logs when a probe, the state fetch or the verifier fails.
"""

import asyncio
import io
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import aiohttp
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.error_text import redact_urls
from common.metric_config import EndpointConfig, MetricConfig, MetricLabels
from common.metric_types import EVMBlockNumberLatencyMetric
from common.metrics_handler import MetricsHandler
from common.state.blockchain_fetcher import BlockchainDataFetcher
from common.verify import AnchorPartialResponseError, fetch_agreed_anchor

KEY = "s3cretkey"


async def fail(request: web.Request) -> web.Response:
    """Answer 503, or HTML where JSON is expected: both raise with the URL."""
    status = int(request.match_info["status"])
    return web.Response(status=status, text="<html>", content_type="text/html")


async def main() -> None:
    logs = io.StringIO()
    logging.getLogger().addHandler(logging.StreamHandler(logs))
    app = web.Application()
    app.router.add_post("/{status}/{key}", fail)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    base = f"http://127.0.0.1:{runner.addresses[0][1]}"
    try:
        for status in (503, 200):
            url = f"{base}/{status}/{KEY}?dkey={KEY}"
            await EVMBlockNumberLatencyMetric(
                handler=cast(MetricsHandler, SimpleNamespace(_instances=[])),
                metric_name="m",
                labels=MetricLabels("r", "r", "chain", "provider"),
                config=MetricConfig(5, EndpointConfig(url)),
            ).collect_metric()
        fetcher = BlockchainDataFetcher(url)
        fetcher._retry_delay = 0
        await fetcher.fetch_latest_data("ethereum")
        async with aiohttp.ClientSession() as session:
            try:
                await fetch_agreed_anchor(session, "0x1", [url])
            except AnchorPartialResponseError as e:
                logging.warning(str(e))
    finally:
        await runner.cleanup()

    text = logs.getvalue()
    assert KEY not in text, "an endpoint key reached the logs"
    assert text.count(base) >= 4 and "503" in text, "host or status missing"
    assert redact_urls(f"wss://u:{KEY}@h.io:1/{KEY}") == "wss://h.io:1"
    print("OK: failures are logged with the host and status, without the key")


if __name__ == "__main__":
    asyncio.run(main())
