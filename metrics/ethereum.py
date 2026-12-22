"""Ethereum EVM metrics implementation for WebSocket and HTTP endpoints."""

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import websockets

from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from common.metric_types import (
    ERC20_TRANSFER_TOPIC,
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
    WebSocketMetric,
)

if TYPE_CHECKING:
    from common.metrics_handler import MetricsHandler

WS_DEFAULT_TIMEOUT = 20

# How far ahead of its own header timestamp a block may reach the probe and
# still count as on time. A sequencer can publish a block just before the
# second its timestamp names, and the probe's clock and the chain's drift by
# tens of milliseconds: Base blocks regularly arrive 0.03-0.08 s "early" by
# the probe's clock. Within this tolerance the arrival is recorded as latency
# 0; further ahead, the timestamp is treated as invalid.
EARLY_BLOCK_TOLERANCE_SECONDS = 1.0


def block_arrival_latency(block_timestamp: int, now: datetime) -> float:
    """Return the seconds between a block's header timestamp and its arrival.

    Args:
        block_timestamp: Header timestamp in Unix seconds.
        now: Arrival time, timezone-aware.

    Returns:
        Seconds from the timestamp to ``now``. Negative, down to
        ``-EARLY_BLOCK_TOLERANCE_SECONDS``, when the block arrived early.

    Raises:
        ValueError: If the block arrived further ahead of its timestamp.
    """
    block_time = datetime.fromtimestamp(block_timestamp, timezone.utc)
    latency: float = (now - block_time).total_seconds()
    if latency < -EARLY_BLOCK_TOLERANCE_SECONDS:
        raise ValueError(
            f"Negative block latency: {latency:.3f}s "
            f"(block_time={block_time.isoformat()}, "
            f"current_time={now.isoformat()})"
        )
    return latency


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for Ethereum: fixed contract query."""

    call_to = "0xc2edad668740f1aa35e4d8f227fb8e17dca888cd"
    call_data = (
        "0x1526fe270000000000000000000000000000000000000000000000000000000000000001"
    )


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for Ethereum."""

    # WETH9 — canonical wrap contract on Ethereum mainnet. Holds millions of
    # ETH; native balance changes on every wrap/unwrap, so successive cron
    # rounds sample meaningfully different values at OLD_BLOCK.
    probe_address = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for Ethereum: USDC transfer logs."""

    log_address = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"  # USDC
    log_topics = (ERC20_TRANSFER_TOPIC,)


class WSBlockLatencyMetric(WebSocketMetric):
    """Collects block latency for EVM providers via a WebSocket connection.

    Suitable for serverless use: connects, subscribes, collects one message,
    and disconnects.
    """

    def __init__(
        self,
        handler: "MetricsHandler",
        metric_name: str,
        labels: MetricLabels,
        config: MetricConfig,
        **kwargs: object,
    ) -> None:
        """Initialize WebSocket block latency metric.

        Args:
            handler: Metrics handler instance
            metric_name: Name of the metric
            labels: Metric labels container
            config: Metric configuration
            **kwargs: Additional arguments including ws_endpoint
        """
        ws_endpoint = kwargs.pop("ws_endpoint", None)
        if ws_endpoint is not None and not isinstance(ws_endpoint, str):
            raise TypeError(f"ws_endpoint must be str, got {type(ws_endpoint)}")
        super().__init__(
            handler=handler,
            metric_name=metric_name,
            labels=labels,
            config=config,
            ws_endpoint=ws_endpoint,
        )
        self.labels.update_label(MetricLabelKey.API_METHOD, "eth_subscribe")

    async def send_with_timeout(
        self,
        websocket: websockets.WebSocketClientProtocol,
        message: str,
        timeout: float,
    ) -> None:
        """Send a message with a timeout."""
        try:
            await asyncio.wait_for(websocket.send(message), timeout)
        except asyncio.TimeoutError as e:
            raise TimeoutError(
                f"WebSocket message send timed out after {timeout} seconds"
            ) from e

    async def recv_with_timeout(
        self,
        websocket: websockets.WebSocketClientProtocol,
        timeout: float,
    ) -> str:
        """Receive a message with a timeout."""
        try:
            raw = await asyncio.wait_for(websocket.recv(), timeout)
            message: str = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            # Log incoming message size in bytes
            message_size: int = len(message.encode("utf-8"))
            logging.info(
                f"WebSocket received {message_size} bytes from "
                f"{self.labels.get_prometheus_labels()}"
            )
            return message
        except asyncio.TimeoutError as e:
            raise TimeoutError(
                f"WebSocket message reception timed out after {timeout} seconds"
            ) from e

    async def subscribe(self, websocket: websockets.WebSocketClientProtocol) -> None:
        """Subscribe to the newHeads event on the WebSocket endpoint.

        Args:
            websocket: WebSocket connection instance

        Raises:
            ValueError: If subscription to newHeads fails
        """
        # Use standard eth_subscribe format without optional parameters
        # The False parameter caused Quicknode to silently accept but never
        # send data
        subscription_msg: str = json.dumps(
            {
                "id": 1,
                "jsonrpc": "2.0",
                "method": "eth_subscribe",
                "params": ["newHeads"],
            }
        )

        await self.send_with_timeout(websocket, subscription_msg, WS_DEFAULT_TIMEOUT)
        response: str = await self.recv_with_timeout(websocket, WS_DEFAULT_TIMEOUT)
        subscription_data = json.loads(response)

        if subscription_data.get("result") is None:
            error_msg = subscription_data.get("error", "Unknown error")
            raise ValueError(f"Subscription to newHeads failed: {error_msg}")

        self.subscription_id = subscription_data["result"]

    async def unsubscribe(self, websocket: websockets.WebSocketClientProtocol) -> None:
        """Unsubscribe from the WebSocket connection.

        Args:
            websocket: WebSocket connection instance
        """
        if self.subscription_id is None:
            logging.warning("No subscription ID available, skipping unsubscribe.")
            return

        unsubscribe_msg: str = json.dumps(
            {
                "id": 2,
                "jsonrpc": "2.0",
                "method": "eth_unsubscribe",
                "params": [self.subscription_id],
            }
        )
        await self.send_with_timeout(websocket, unsubscribe_msg, WS_DEFAULT_TIMEOUT)
        await self.recv_with_timeout(websocket, WS_DEFAULT_TIMEOUT)

    async def listen_for_data(
        self, websocket: websockets.WebSocketClientProtocol
    ) -> dict[str, Any] | None:
        """Listen for a single data message from the WebSocket.

        Args:
            websocket: WebSocket connection instance

        Returns:
            Block data dict if received successfully, None otherwise

        Raises:
            asyncio.TimeoutError: If no message received within timeout period
        """
        response: str = await self.recv_with_timeout(websocket, WS_DEFAULT_TIMEOUT)
        response_data = json.loads(response)
        if "params" in response_data:
            block: dict[str, Any] = response_data["params"]["result"]
            return block
        return None

    def process_data(self, block: dict[str, Any]) -> float:
        """Calculate block latency in seconds.

        Args:
            block (dict): Block data containing timestamp

        Returns:
            float: Latency in seconds between block timestamp and current time;
            0 for a block that arrived slightly ahead of its timestamp (see
            ``EARLY_BLOCK_TOLERANCE_SECONDS``).

        Raises:
            ValueError: If block timestamp is invalid, missing, or too far in
                the future
        """
        block_timestamp = int(block.get("timestamp", "0x0"), 16)
        latency = block_arrival_latency(block_timestamp, datetime.now(timezone.utc))
        if latency < 0:
            logging.info(
                f"Block arrived {-latency:.3f}s before its timestamp, "
                f"recorded as 0: {self.labels.get_prometheus_labels()}"
            )
            return 0.0
        return latency
