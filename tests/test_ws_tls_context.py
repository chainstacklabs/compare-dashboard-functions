"""Self-check for WebSocket TLS setup: python tests/test_ws_tls_context.py

Fails if secure WebSocket connects stop sharing one TLS context (each new
context reloads the CA bundle and stalls the event loop), or if a plain
ws:// connect gets a TLS argument, which websockets rejects.
"""

import asyncio
import ssl
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import websockets

from common.metric_types import WS_SSL_CONTEXT, WebSocketMetric


class ProbeMetric(WebSocketMetric):
    """Concrete WebSocketMetric; only ``connect`` is exercised."""

    def __init__(self, ws_endpoint: str) -> None:
        self.ws_endpoint = ws_endpoint

    async def subscribe(self, websocket: Any) -> None:
        pass

    async def unsubscribe(self, websocket: Any) -> None:
        pass

    async def listen_for_data(self, websocket: Any) -> dict[str, Any] | None:
        return None

    def process_data(self, data: Any) -> float:
        return 0.0


async def main() -> None:
    calls: list[dict[str, Any]] = []

    async def fake_connect(uri: str, **kwargs: Any) -> object:
        calls.append(kwargs)
        return object()

    websockets_module: Any = websockets
    websockets_module.connect = fake_connect

    assert isinstance(WS_SSL_CONTEXT, ssl.SSLContext)
    assert WS_SSL_CONTEXT.verify_mode == ssl.CERT_REQUIRED, "TLS verification off"
    assert WS_SSL_CONTEXT.check_hostname, "hostname check off"

    for endpoint in ("wss://a.example/ws", "WSS://b.example/ws"):
        await ProbeMetric(endpoint).connect()
    await ProbeMetric("ws://c.example/ws").connect()

    assert calls[0]["ssl"] is WS_SSL_CONTEXT, "wss:// did not use the shared context"
    assert calls[1]["ssl"] is WS_SSL_CONTEXT, "WSS:// did not use the shared context"
    assert calls[2]["ssl"] is None, "ws:// got a TLS argument"

    print("OK: secure WebSockets share one verified TLS context; ws:// gets none")


asyncio.run(main())
