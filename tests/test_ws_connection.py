"""Self-check for WebSocket connection handling: python tests/test_ws_connection.py

Fails if secure WebSocket connects stop sharing one TLS context (each new
context reloads the CA bundle and stalls the event loop), if a plain ws://
connect gets a TLS argument (websockets rejects one), or if cleanup after a
budget cut can hold the round past the time left for the Grafana push.
"""

import asyncio
import json
import ssl
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import websockets

from common.metric_config import (
    EndpointConfig,
    MetricConfig,
    MetricLabelKey,
    MetricLabels,
)
from common.metric_types import WS_CLEANUP_TIMEOUT, WS_SSL_CONTEXT, WebSocketMetric
from common.metrics_handler import MetricsHandler


class SilentProviderMetric(WebSocketMetric):
    """Subscribes, then never gets a block or an unsubscribe reply."""

    def __init__(self, ws_endpoint: str) -> None:
        handler = cast(MetricsHandler, SimpleNamespace(_instances=[]))
        super().__init__(
            handler,
            "test_metric",
            MetricLabels(
                source_region="test",
                target_region="test",
                blockchain="test",
                provider="test",
            ),
            MetricConfig(55, EndpointConfig(ws_endpoint=ws_endpoint)),
        )

    async def subscribe(self, websocket: websockets.WebSocketClientProtocol) -> None:
        await websocket.send(json.dumps({"method": "subscribe"}))

    async def unsubscribe(self, websocket: websockets.WebSocketClientProtocol) -> None:
        await websocket.send(json.dumps({"method": "unsubscribe"}))
        await websocket.recv()  # the provider never answers

    async def listen_for_data(
        self, websocket: websockets.WebSocketClientProtocol
    ) -> dict[str, Any] | None:
        await websocket.recv()  # no block ever arrives
        return None

    def process_data(self, data: Any) -> float:
        return 0.0


async def check_tls_arguments() -> None:
    """One verified TLS context for every wss:// connect; none for ws://."""
    calls: list[dict[str, Any]] = []

    async def fake_connect(uri: str, **kwargs: Any) -> object:
        calls.append(kwargs)
        return object()

    websockets_module: Any = websockets
    real_connect = websockets_module.connect
    websockets_module.connect = fake_connect
    try:
        for endpoint in ("wss://a.example/ws", "WSS://b.example/ws", "ws://c/ws"):
            await SilentProviderMetric(endpoint).connect()
    finally:
        websockets_module.connect = real_connect

    assert isinstance(WS_SSL_CONTEXT, ssl.SSLContext)
    assert WS_SSL_CONTEXT.verify_mode == ssl.CERT_REQUIRED, "TLS verification off"
    assert WS_SSL_CONTEXT.check_hostname, "hostname check off"
    assert calls[0]["ssl"] is WS_SSL_CONTEXT, "wss:// did not use the shared context"
    assert calls[1]["ssl"] is WS_SSL_CONTEXT, "WSS:// did not use the shared context"
    assert calls[2]["ssl"] is None, "ws:// got a TLS argument"
    assert all(c["close_timeout"] == WS_CLEANUP_TIMEOUT for c in calls), (
        "close handshake not bounded by WS_CLEANUP_TIMEOUT"
    )


async def check_cleanup_after_budget_cut() -> None:
    """The round waits for a budget-cut metric's cleanup, so it must be capped.

    Uncapped, unsubscribe alone could wait 40 s for a silent provider and run
    the function past maxDuration, losing the round's Grafana push.
    """

    async def silent_provider(websocket: Any) -> None:
        async for _ in websocket:  # read everything, answer nothing
            pass

    async with websockets.serve(silent_provider, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        metric = SilentProviderMetric(f"ws://127.0.0.1:{port}")
        budget = 0.3
        started = time.monotonic()
        await MetricsHandler._run_within_budget(metric, time.monotonic() + budget)
        elapsed = time.monotonic() - started

    limit = budget + 2 * WS_CLEANUP_TIMEOUT
    assert elapsed < limit, f"cleanup held the round {elapsed:.2f}s (limit {limit}s)"
    assert metric.labels.get_label(MetricLabelKey.RESPONSE_STATUS) == "failed", (
        "budget-cut metric was not marked failed"
    )


async def main() -> None:
    await check_tls_arguments()
    await check_cleanup_after_budget_cut()
    print(
        "OK: secure WebSockets share one verified TLS context; ws:// gets none; "
        "cleanup after a budget cut is capped"
    )


if __name__ == "__main__":
    asyncio.run(main())
