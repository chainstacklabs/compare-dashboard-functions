"""Base classes for WebSocket and HTTP metric collection."""

import asyncio
import contextlib
import logging
import socket
import ssl
import time
from abc import abstractmethod
from typing import Any, ClassVar
from urllib.parse import urlsplit

import aiohttp
import websockets

from common.base_metric import BaseMetric
from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from common.metrics_handler import MetricsHandler

MAX_RETRIES = 2

# One TLS context for every secure WebSocket, built once per process like
# aiohttp's. Left to itself, websockets builds a new one per connection, and
# loading the system CA bundle each time blocks the event loop.
WS_SSL_CONTEXT = ssl.create_default_context()

# Bounds WebSocket cleanup: unsubscribe is capped at this, and it is the
# connection's close_timeout, with which websockets finishes close() within
# 5x this for a client. Cleanup is a courtesy to the provider once the value
# is taken, but when the round budget cancels a metric the round waits for it,
# and the Grafana push still has to fit in the function's maxDuration after.
WS_CLEANUP_TIMEOUT = 1.0


class PeerAddressRecorder:
    """Record the IP address a session's requests are connected to.

    The connection is gone by the time ``session.post`` returns: aiohttp hands
    it back to the pool, or closes it when the server sent
    ``Connection: close``. So the address is read as soon as a connection is
    up: ``socket_factory`` keeps every socket the connector opens, and the
    ``on_connection_create_end`` trace hook asks them for their peer. A reused
    pooled connection keeps the address recorded when it was created.
    """

    def __init__(self) -> None:
        """Start with no sockets and no address."""
        self.ip: str | None = None
        self._sockets: list[socket.socket] = []

    def socket_factory(self, addr_info: tuple[Any, ...]) -> socket.socket:
        """Create a socket the way aiohttp's default factory does, and keep it."""
        family, type_, proto, _, _ = addr_info
        sock = socket.socket(family=family, type=type_, proto=proto)
        self._sockets.append(sock)
        return sock

    async def on_connection_created(
        self, session: Any, context: Any, params: Any
    ) -> None:
        """Read the peer of the socket that just connected.

        Never raises: the address is diagnostic, and an exception in a trace
        hook would fail the probe it runs in.
        """
        self.ip = None
        for sock in self._sockets:
            try:
                self.ip = str(sock.getpeername()[0])
                return
            except OSError:
                continue  # closed, or lost the happy-eyeballs race
            except Exception:
                logging.warning("Could not read probe peer address", exc_info=True)
                return


class WebSocketMetric(BaseMetric):
    """WebSocket metric for collecting real-time data.

    Measures time-to-next-block, which is dominated by chain block time
    (seconds), so it is exempt from the measurement gate — see
    ``BaseMetric.serialise_measurement``.
    """

    serialise_measurement: ClassVar[bool] = False

    def __init__(
        self,
        handler: "MetricsHandler",
        metric_name: str,
        labels: MetricLabels,
        config: MetricConfig,
        ws_endpoint: str | None = None,
        http_endpoint: str | None = None,
    ) -> None:
        """Initialise WebSocket metric and set up subscription ID tracking."""
        super().__init__(
            handler, metric_name, labels, config, ws_endpoint, http_endpoint
        )
        self.subscription_id: int | None = None

    @abstractmethod
    async def subscribe(self, websocket: websockets.WebSocketClientProtocol) -> None:
        """Sets up WebSocket subscription."""

    @abstractmethod
    async def unsubscribe(self, websocket: websockets.WebSocketClientProtocol) -> None:
        """Cleans up WebSocket subscription."""

    @abstractmethod
    async def listen_for_data(
        self, websocket: websockets.WebSocketClientProtocol
    ) -> dict[str, Any] | None:
        """Receives WebSocket data."""

    async def connect(self) -> websockets.WebSocketClientProtocol:
        """Creates WebSocket connection."""
        if self.ws_endpoint is None:
            raise ValueError("No WebSocket endpoint configured for this metric")
        # websockets rejects an ssl argument for a plain ws:// URI.
        secure = urlsplit(self.ws_endpoint).scheme == "wss"
        websocket: websockets.WebSocketClientProtocol = await websockets.connect(
            self.ws_endpoint,
            ssl=WS_SSL_CONTEXT if secure else None,
            ping_timeout=10,
            open_timeout=10,
            close_timeout=WS_CLEANUP_TIMEOUT,
        )
        return websocket

    async def collect_metric(self) -> None:
        """Collects single WebSocket message."""
        websocket = None

        async def _collect_ws_data() -> Any:
            nonlocal websocket
            websocket = await self.connect()
            await self.subscribe(websocket)
            data = await self.listen_for_data(websocket)

            if data is not None:
                return data
            raise ValueError("No data in response")

        try:
            data = await asyncio.wait_for(
                _collect_ws_data(), timeout=self.config.timeout
            )
            latency: int | float = self.process_data(data)
            self.update_metric_value(latency)
            self.mark_success()

        except asyncio.TimeoutError:
            self.mark_failure()
            self.handle_error(
                TimeoutError(
                    f"WebSocket metric collection exceeded "
                    f"{self.config.timeout}s timeout"
                )
            )

        except Exception as e:
            self.mark_failure()
            self.handle_error(e)

        finally:
            if websocket:
                # Always attempt unsubscribe so provider knows to stop sending data
                try:
                    await asyncio.wait_for(
                        self.unsubscribe(websocket), WS_CLEANUP_TIMEOUT
                    )
                except asyncio.CancelledError:
                    logging.info("Unsubscribe interrupted by cancellation")
                except Exception as e:
                    logging.debug(f"Unsubscribe attempt on closed connection: {e!s}")

                # Close can be called even on closed connections (it's idempotent).
                # Not wrapped in a timeout: close_timeout bounds it, and cutting
                # it short would leave its connection-closing task running.
                try:
                    await websocket.close()
                except asyncio.CancelledError:
                    logging.info("WebSocket close interrupted by cancellation")
                except Exception as e:
                    logging.debug(f"WebSocket close attempt: {e!s}")


class HttpMetric(BaseMetric):
    """HTTP metric for API data collection."""

    @abstractmethod
    async def fetch_data(self) -> float | None:
        """Fetches HTTP endpoint data."""

    def get_endpoint(self) -> str:
        """Returns appropriate endpoint based on method."""
        return str(self.config.endpoints.get_endpoint())

    async def collect_metric(self) -> None:
        """Collect a single HTTP metric, applying timeout and error handling."""
        try:
            data = await asyncio.wait_for(
                self.fetch_data(), timeout=self.config.timeout
            )
            if data is not None:
                latency: int | float = self.process_data(data)
                self.update_metric_value(latency)
                self.mark_success()
                return
            raise ValueError("No data in response")
        except asyncio.TimeoutError:
            self.mark_failure()
            self.handle_error(
                TimeoutError(
                    f"Metric collection exceeded {self.config.timeout}s timeout"
                )
            )
        except Exception as e:
            self.mark_failure()
            self.handle_error(e)


class HttpCallLatencyMetricBase(HttpMetric):
    """Base class for JSON-RPC HTTP endpoint latency metrics.

    Handles request configuration, state validation, and response time measurement
    for blockchain RPC endpoints.
    """

    @property
    @abstractmethod
    def method(self) -> str:
        """RPC method name to be implemented by subclasses."""
        pass

    def __init__(
        self,
        handler: "MetricsHandler",
        metric_name: str,
        labels: MetricLabels,
        config: MetricConfig,
        method_params: dict[str, Any] | list[Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialise metric, validate state, and build the base JSON-RPC request."""
        state_data = kwargs.get("state_data", {})
        if not self.validate_state(state_data):
            raise ValueError(f"Invalid state data for {self.method}")

        super().__init__(
            handler=handler,
            metric_name=metric_name,
            labels=labels,
            config=config,
        )

        self.method_params: dict[str, Any] | list[Any] = (
            self.get_params_from_state(state_data)
            if method_params is None
            else method_params
        )
        self.labels.update_label(MetricLabelKey.API_METHOD, self.method)
        self._base_request = self._build_base_request()
        self._captured_block_number: int | None = None
        self._captured_balance: int | None = None
        self._captured_peer_ip: str | None = None
        self._captured_conn_time: float | None = None

    def mark_failure(self) -> None:
        """Mark metric as failed and clear any captured response fields."""
        super().mark_failure()
        self._captured_block_number = None
        self._captured_balance = None
        self._captured_peer_ip = None
        self._captured_conn_time = None

    def _build_base_request(self) -> dict[str, Any]:
        """Build the base JSON-RPC request object."""
        request = {
            "id": 1,
            "jsonrpc": "2.0",
            "method": self.method,
        }
        if self.method_params:
            request["params"] = self.method_params
        return request

    @staticmethod
    def validate_state(state_data: dict[str, Any]) -> bool:
        """Validate blockchain state data."""
        return True

    @staticmethod
    def get_params_from_state(
        state_data: dict[str, Any],
    ) -> dict[str, Any] | list[Any]:
        """Get RPC method parameters from state data."""
        return {}

    async def _process_response(
        self,
        response: aiohttp.ClientResponse,
        response_time: float,
        conn_time: float,
    ) -> float:
        """Validate response and return RPC time excluding connection overhead."""
        try:
            if response.status != 200:
                raise aiohttp.ClientResponseError(
                    request_info=response.request_info,
                    history=(),
                    status=response.status,
                    message=f"Status code: {response.status}",
                    headers=response.headers,
                )

            json_response = await response.json()
            if "error" in json_response:
                raise ValueError(f"JSON-RPC error: {json_response['error']}")

            try:
                self._on_json_response(json_response)
            except Exception:
                logging.warning(
                    f"Response capture failed for {self.method}", exc_info=True
                )
                self._captured_block_number = None
                self._captured_balance = None

            rpc_time = response_time - conn_time
            if rpc_time < 0:
                raise ValueError(
                    f"Negative RPC time: {rpc_time:.6f}s "
                    f"(response={response_time:.6f}s, conn={conn_time:.6f}s)"
                )
            return rpc_time
        finally:
            response.release()

    async def fetch_data(self) -> float:
        """Measure single request latency with detailed timing."""
        endpoint: str | None = self.config.endpoints.get_endpoint()
        if endpoint is None:
            raise ValueError("No HTTP endpoint configured for this metric")

        # Add trace config for detailed timing
        trace_config = aiohttp.TraceConfig()
        timing: dict[str, float] = {}

        async def on_connection_create_start(
            session: Any, context: Any, params: Any
        ) -> None:
            timing["conn_start"] = time.monotonic()

        async def on_connection_create_end(
            session: Any, context: Any, params: Any
        ) -> None:
            timing["conn_end"] = time.monotonic()

        # The peer read is registered before conn_end is stamped, so its cost
        # falls inside conn_time, which is subtracted from the reported latency.
        peer = PeerAddressRecorder()
        trace_config.on_connection_create_start.append(on_connection_create_start)
        trace_config.on_connection_create_end.append(peer.on_connection_created)
        trace_config.on_connection_create_end.append(on_connection_create_end)

        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(socket_factory=peer.socket_factory),
            trace_configs=[trace_config],
        ) as session:
            response_time = 0.0
            response = None

            for retry_count in range(MAX_RETRIES):
                start_time: float = time.monotonic()
                response = await self._send_request(session, endpoint)
                response_time = time.monotonic() - start_time
                self._captured_peer_ip = peer.ip

                if response.status == 429 and retry_count < MAX_RETRIES - 1:
                    # Capped: this sleep runs while holding the measurement
                    # gate, so an uncapped Retry-After header would let one
                    # rate-limited provider burn the shared budget. Retry-After
                    # may also be an HTTP-date; fall back to the default then.
                    try:
                        retry_after = int(response.headers.get("Retry-After", 3))
                    except ValueError:
                        retry_after = 3
                    wait_time = min(retry_after, 5)
                    response.release()
                    await asyncio.sleep(wait_time)
                    continue

                break

            conn_time = (
                timing["conn_end"] - timing["conn_start"]
                if "conn_start" in timing and "conn_end" in timing
                else 0
            )

            if not response:
                raise ValueError("No response received")

            self._captured_conn_time = conn_time
            return await self._process_response(response, response_time, conn_time)

    async def _send_request(
        self, session: aiohttp.ClientSession, endpoint: str
    ) -> aiohttp.ClientResponse:
        """Send the request without retry logic."""
        return await session.post(
            endpoint,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json=self._base_request,
        )

    def _on_json_response(self, json_response: dict[str, Any]) -> None:
        """Hook called after a successful JSON-RPC response.

        Override in subclasses to capture response fields (e.g. block number).
        The default implementation does nothing.
        """

    def process_data(self, value: float) -> float:
        """Process raw latency measurement."""
        return value


class EVMBlockNumberLatencyMetric(HttpCallLatencyMetricBase):
    """Shared eth_blockNumber metric used by all EVM chains.

    Captures the returned block number for cross-provider lag computation.
    """

    @property
    def method(self) -> str:
        """Return the eth_blockNumber RPC method name."""
        return "eth_blockNumber"

    @staticmethod
    def get_params_from_state(state_data: dict[str, Any]) -> list[Any]:
        """Return empty params list for eth_blockNumber (JSON-RPC positional params)."""
        return []

    def _on_json_response(self, json_response: dict[str, Any]) -> None:
        """Parse hex block number from eth_blockNumber response."""
        result = json_response.get("result")
        if isinstance(result, str):
            with contextlib.suppress(ValueError):
                self._captured_block_number = int(result, 16)


class EVMAccBalanceLatencyMetric(HttpCallLatencyMetricBase):
    """Shared eth_getBalance latency metric for EVM chains.

    Subclasses set ``probe_address`` (a hex-string EOA or contract) and inherit
    everything else. Mirrors the ``EVMBlockNumberLatencyMetric`` pattern so each
    chain's ``HTTPAccBalanceLatencyMetric`` is a two-line subclass.

    Captures the returned balance into ``_captured_balance`` for the verified-
    correctness emit step (``MetricsHandler._emit_observed_balances``); also
    stashes ``_old_block_hex`` (verbatim from ``state_data["old_block"]``) so
    the emit step can tag the per-value ``block_number`` label without
    depending on ``method_params`` shape.
    """

    probe_address: ClassVar[str]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Stash the historical block hex for the balance_observed emit step."""
        state_data = kwargs.get("state_data") or {}
        super().__init__(*args, **kwargs)
        # validate_state guarantees old_block is present, so direct access is safe.
        self._old_block_hex: str = state_data["old_block"]

    @property
    def method(self) -> str:
        """Return the eth_getBalance RPC method name."""
        return "eth_getBalance"

    @staticmethod
    def validate_state(state_data: dict[str, Any]) -> bool:
        """Validate that the historical block number is present in state data."""
        return bool(state_data and state_data.get("old_block"))

    @classmethod
    def get_params_from_state(cls, state_data: dict[str, Any]) -> list[Any]:
        """Build eth_getBalance params using the subclass's probe_address."""
        return [cls.probe_address, state_data["old_block"]]

    def _on_json_response(self, json_response: dict[str, Any]) -> None:
        """Parse hex balance from eth_getBalance response."""
        result = json_response.get("result")
        if isinstance(result, str):
            with contextlib.suppress(ValueError):
                self._captured_balance = int(result, 16)


ERC20_TRANSFER_TOPIC = (
    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
)
"""Topic 0 of the ERC-20 ``Transfer(address,address,uint256)`` event."""

GET_LOGS_BLOCK_SPAN = 100
"""Blocks in each eth_getLogs query, counted from the state's old block."""


class EVMEthCallLatencyMetric(HttpCallLatencyMetricBase):
    """Shared eth_call latency metric for EVM chains.

    Subclasses set ``call_to`` (the contract) and ``call_data`` (the encoded
    call). The call runs at ``latest``.
    """

    call_to: ClassVar[str]
    call_data: ClassVar[str]

    @property
    def method(self) -> str:
        """Return the eth_call RPC method name."""
        return "eth_call"

    @classmethod
    def get_params_from_state(cls, state_data: dict[str, Any]) -> list[Any]:
        """Build eth_call params from the subclass's contract and call data."""
        return [{"to": cls.call_to, "data": cls.call_data}, "latest"]


class EVMTxReceiptLatencyMetric(HttpCallLatencyMetricBase):
    """Shared eth_getTransactionReceipt latency metric for EVM chains."""

    @property
    def method(self) -> str:
        """Return the eth_getTransactionReceipt RPC method name."""
        return "eth_getTransactionReceipt"

    @staticmethod
    def validate_state(state_data: dict[str, Any]) -> bool:
        """Validate that the state holds a transaction hash."""
        return bool(state_data and state_data.get("tx"))

    @staticmethod
    def get_params_from_state(state_data: dict[str, Any]) -> list[Any]:
        """Build params from the state's transaction hash."""
        return [state_data["tx"]]


class EVMDebugTraceTxLatencyMetric(HttpCallLatencyMetricBase):
    """Shared debug_traceTransaction latency metric for EVM chains."""

    @property
    def method(self) -> str:
        """Return the debug_traceTransaction RPC method name."""
        return "debug_traceTransaction"

    @staticmethod
    def validate_state(state_data: dict[str, Any]) -> bool:
        """Validate that the state holds a transaction hash."""
        return bool(state_data and state_data.get("tx"))

    @staticmethod
    def get_params_from_state(state_data: dict[str, Any]) -> list[Any]:
        """Trace the state's transaction with the call tracer."""
        return [state_data["tx"], {"tracer": "callTracer"}]


class EVMDebugTraceBlockByNumberLatencyMetric(HttpCallLatencyMetricBase):
    """Shared debug_traceBlockByNumber latency metric for EVM chains."""

    @property
    def method(self) -> str:
        """Return the debug_traceBlockByNumber RPC method name."""
        return "debug_traceBlockByNumber"

    @staticmethod
    def get_params_from_state(state_data: dict[str, Any]) -> list[Any]:
        """Trace the latest block with the call tracer."""
        return ["latest", {"tracer": "callTracer"}]


class EVMGetLogsLatencyMetric(HttpCallLatencyMetricBase):
    """Shared eth_getLogs latency metric for EVM chains.

    Subclasses set ``log_address`` (the contract whose logs are read) and,
    optionally, ``log_topics``. The query covers ``GET_LOGS_BLOCK_SPAN`` blocks
    from the state's old block.
    """

    log_address: ClassVar[str]
    log_topics: ClassVar[tuple[str, ...]] = ()

    @property
    def method(self) -> str:
        """Return the eth_getLogs RPC method name."""
        return "eth_getLogs"

    @staticmethod
    def validate_state(state_data: dict[str, Any]) -> bool:
        """Validate that the historical block number is present in state data."""
        return bool(state_data and state_data.get("old_block"))

    @classmethod
    def get_params_from_state(cls, state_data: dict[str, Any]) -> list[Any]:
        """Build an eth_getLogs filter over the subclass's contract."""
        from_block_hex: str = state_data["old_block"]
        log_filter: dict[str, Any] = {
            "fromBlock": from_block_hex,
            "toBlock": hex(int(from_block_hex, 16) + GET_LOGS_BLOCK_SPAN),
            "address": cls.log_address,
        }
        if cls.log_topics:
            log_filter["topics"] = list(cls.log_topics)
        return [log_filter]
