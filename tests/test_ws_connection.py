"""Self-check for WebSocket connection handling: python tests/test_ws_connection.py

Fails if secure WebSocket connects stop sharing one TLS context (each new
context reloads the CA bundle and stalls the event loop), if a plain ws://
connect gets a TLS argument (websockets rejects one), or if cleanup after a
budget cut can hold the round past the time left for the Grafana push.
"""

import asyncio
import ssl
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import websockets

from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from common.metric_types import WS_CLEANUP_TIMEOUT, WS_SSL_CONTEXT, WebSocketMetric
from common.metrics_handler import MetricsHandler


class ProbeMetric(WebSocketMetric):
    """Concrete WebSocketMetric whose provider never answers after connecting."""

    def __init__(self, ws_endpoint: str) -> None:
        self.ws_endpoint = ws_endpoint
        self.values = {}
        self.labels = MetricLabels(
            source_region="test",
            target_region="test",
            blockchain="test",
            provider="test",
        )
        self.config = MetricConfig(timeout=55, max_latency=55)

    async def subscribe(self, websocket: Any) -> None:
        pass

    async def unsubscribe(self, websocket: Any) -> None:
        await asyncio.sleep(60)

    async def listen_for_data(self, websocket: Any) -> dict[str, Any] | None:
        await asyncio.sleep(60)
        return None

    def process_data(self, data: Any) -> float:
        return 0.0


class HangingSocket:
    """Stands in for a connection whose close handshake never completes."""

    async def close(self) -> None:
        await asyncio.sleep(60)


async def main() -> None:
    calls: list[dict[str, Any]] = []

    async def fake_connect(uri: str, **kwargs: Any) -> object:
        calls.append(kwargs)
        return HangingSocket()

    websockets_module: Any = websockets
    websockets_module.connect = fake_connect

    # 1. One verified TLS context for every wss:// connect; none for ws://.
    assert isinstance(WS_SSL_CONTEXT, ssl.SSLContext)
    assert WS_SSL_CONTEXT.verify_mode == ssl.CERT_REQUIRED, "TLS verification off"
    assert WS_SSL_CONTEXT.check_hostname, "hostname check off"

    for endpoint in ("wss://a.example/ws", "WSS://b.example/ws"):
        await ProbeMetric(endpoint).connect()
    await ProbeMetric("ws://c.example/ws").connect()

    assert calls[0]["ssl"] is WS_SSL_CONTEXT, "wss:// did not use the shared context"
    assert calls[1]["ssl"] is WS_SSL_CONTEXT, "WSS:// did not use the shared context"
    assert calls[2]["ssl"] is None, "ws:// got a TLS argument"
    assert calls[0]["close_timeout"] <= WS_CLEANUP_TIMEOUT, "close handshake uncapped"

    # 2. The round budget cuts a metric whose provider stopped answering. The
    #    round waits for its cleanup, so unsubscribe and close must be capped:
    #    uncapped, they could run past maxDuration and lose the Grafana push.
    metric = ProbeMetric("wss://a.example/ws")
    budget = 0.2
    started = time.monotonic()
    await MetricsHandler._run_within_budget(metric, time.monotonic() + budget)
    elapsed = time.monotonic() - started
    limit = budget + 2 * WS_CLEANUP_TIMEOUT + 0.5
    assert elapsed < limit, f"cleanup held the round {elapsed:.2f}s (limit {limit}s)"
    assert metric.labels.get_label(MetricLabelKey.RESPONSE_STATUS) == "failed", (
        "budget-cut metric was not marked failed"
    )

    print(
        "OK: secure WebSockets share one verified TLS context; ws:// gets none; "
        "cleanup after a budget cut is capped"
    )


asyncio.run(main())
