"""Handlers for serverless metric collection and pushing."""

import asyncio
import collections
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from typing import Any, ClassVar

import aiohttp

from common.balance_hash import hash_balance_to_float
from common.base_metric import BaseMetric
from common.factory import MetricFactory, MetricSpec
from common.head_snapshot import (
    HeadQuery,
    HeadSnapshotRecord,
    block_lags,
    read_heads,
)
from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from common.state.blockchain_state import BlockchainState
from common.verify.providers import CHAINSTACK_PROVIDER_NAME
from config.defaults import MetricsServiceConfig


@dataclass(frozen=True)
class GrafanaConfig:
    """Grafana push settings and per-metric limits, read once at startup."""

    current_region: str | None
    url: str | None
    user: str | None
    api_key: str | None
    push_retries: int
    push_retry_delay: int
    push_timeout: int
    metric_request_timeout: int
    metric_max_latency: int

    @classmethod
    def from_env(cls) -> "GrafanaConfig":
        """Build from environment variables and ``MetricsServiceConfig``."""
        return cls(
            current_region=os.getenv("VERCEL_REGION"),  # System env var
            url=os.environ.get("GRAFANA_URL"),
            user=os.environ.get("GRAFANA_USER"),
            api_key=os.environ.get("GRAFANA_API_KEY"),
            push_retries=MetricsServiceConfig.GRAFANA_PUSH_MAX_RETRIES,
            push_retry_delay=MetricsServiceConfig.GRAFANA_PUSH_RETRY_DELAY,
            push_timeout=MetricsServiceConfig.GRAFANA_PUSH_TIMEOUT,
            metric_request_timeout=MetricsServiceConfig.METRIC_REQUEST_TIMEOUT,
            metric_max_latency=MetricsServiceConfig.METRIC_MAX_LATENCY,
        )


class MetricsHandler:
    """Manages collection and pushing of blockchain metrics."""

    def __init__(
        self,
        blockchain: str,
        metrics: Sequence[MetricSpec],
        head_query: HeadQuery | None = None,
    ) -> None:
        """Initialise handler with blockchain name, metric classes and head call.

        ``head_query`` turns on the block lag snapshot. Only the read probes set
        it; handlers without it, such as the Solana landing probe, skip it.
        """
        self._instances: list[BaseMetric] = []
        self.blockchain: str = blockchain
        self.metrics: Sequence[MetricSpec] = metrics
        self.head_query: HeadQuery | None = head_query
        self.grafana_config = GrafanaConfig.from_env()

    def _emit_block_numbers(self) -> None:
        """Emit raw block numbers for each instance that captured one.

        Stores the block number as metric_type="block_number" so Grafana can
        compute relative lag at query time using max(block_number) - provider_value.
        Only HTTP JSON-RPC metrics (HttpCallLatencyMetricBase subclasses) carry
        the _captured_block_number attribute; others are skipped via getattr.

        Returns:
            None
        """
        for instance in self._instances:
            block_number = getattr(instance, "_captured_block_number", None)
            if block_number is not None:
                instance.update_metric_value(block_number, "block_number")

    def _emit_observed_balances(self) -> None:
        """Emit hashed observed balances for instances that captured one.

        Mirrors ``_emit_block_numbers``. For each instance with a captured
        balance, emits ``metric_type=balance_observed`` with the per-value
        ``block_number`` label set to the verbatim hex string from
        ``state_data["old_block"]`` — so query-time joins (observed↔verified
        in v2; observed-vs-observed in v1) match on identical strings.

        Only ``EVMAccBalanceLatencyMetric`` subclasses carry both
        ``_captured_balance`` and ``_old_block_hex``; everything else is
        skipped via getattr. Hyperliquid joined this path 2026-05-19 (Data
        agreement on HyperEVM balances at depth where dRPC/Alchemy converge).

        Returns:
            None
        """
        for instance in self._instances:
            balance = getattr(instance, "_captured_balance", None)
            if balance is None:
                continue
            block_hex = getattr(instance, "_old_block_hex", None)
            if not block_hex:
                continue
            instance.update_metric_value(
                hash_balance_to_float(balance),
                "balance_observed",
                labels={"block_number": block_hex},
            )

    def _emit_observed_accounts(self) -> None:
        """Emit hashed observed account states (Solana Data agreement).

        Structurally identical to ``_emit_observed_balances`` but for non-EVM
        chains: Solana's ``getAccountInfo`` at the latest finalized slot. The
        captured hash already lives on the instance as
        ``_captured_account_hash`` (pre-hashed to a 52-bit float by
        ``common.balance_hash.hash_bytes_to_float``). The per-value
        ``block_number`` label carries the round's old slot, which groups one
        round's answers so the Grafana panel compares providers within it.

        Returns:
            None
        """
        for instance in self._instances:
            account_hash = getattr(instance, "_captured_account_hash", None)
            if account_hash is None:
                continue
            anchor_hex = getattr(instance, "_anchor_slot_hex", None)
            if not anchor_hex:
                continue
            instance.update_metric_value(
                account_hash,
                "account_observed",
                labels={"block_number": anchor_hex},
            )

    def _route_instances(self) -> list[BaseMetric]:
        """Chainstack HTTP probes that succeeded and recorded their peer IP."""
        return [
            instance
            for instance in self._instances
            if instance.labels.get_label(MetricLabelKey.PROVIDER)
            == CHAINSTACK_PROVIDER_NAME
            and getattr(instance, "_captured_peer_ip", None) is not None
            and "response_time" in instance.values
        ]

    @staticmethod
    async def _fetch_source() -> dict[str, str]:
        """Read this invocation's egress IP and its location from the trace endpoint.

        Never raises: on any failure every field is ``unknown``, so the route
        is still recorded and the missing source shows as such.
        """
        fields = {"ip": "unknown", "loc": "unknown", "colo": "unknown"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    MetricsServiceConfig.SOURCE_TRACE_URL,
                    timeout=aiohttp.ClientTimeout(
                        total=MetricsServiceConfig.SOURCE_TRACE_TIMEOUT
                    ),
                ) as response:
                    response.raise_for_status()
                    text = await response.text()
            pairs = dict(
                line.split("=", 1) for line in text.splitlines() if "=" in line
            )
            fields.update({k: pairs[k] for k in fields if pairs.get(k)})
        except Exception:
            logging.warning(
                "Could not read the probe source from the trace endpoint", exc_info=True
            )
        return {f"source_{k}": v for k, v in fields.items()}

    def _emit_routes(self, instances: list[BaseMetric], source: dict[str, str]) -> None:
        """Emit each Chainstack probe's connect and RPC time with its route.

        Mirrors ``_emit_block_numbers``. The values go out under
        ``ROUTE_METRIC_NAME``, not the instance's metric name, so the IPs never
        reach the public dashboards that read ``response_latency_seconds``.

        Returns:
            None
        """
        for instance in instances:
            labels = {
                "peer_ip": str(getattr(instance, "_captured_peer_ip", "")),
                **source,
            }
            phases = {
                "route_rpc": instance.values["response_time"].value,
                "route_connect": getattr(instance, "_captured_conn_time", None),
            }
            for value_type, value in phases.items():
                if value is not None:
                    instance.update_metric_value(
                        value,
                        value_type,
                        labels=labels,
                        measurement=MetricsServiceConfig.ROUTE_METRIC_NAME,
                    )

    def get_metrics_influx_format(self) -> list[str]:
        """Returns all metric values in Influx format."""
        metrics = []
        for instance in self._instances:
            if instance.values:
                metrics.extend(instance.get_influx_format())
        return metrics

    def get_metrics_text(self) -> str:
        """Returns all metrics as a newline-joined Influx line protocol string."""
        current_time = int(time.time_ns())
        metrics: list[str] = self.get_metrics_influx_format()
        return "\n".join(f"{metric} {current_time}" for metric in metrics)

    @staticmethod
    async def _run_within_budget(metric: BaseMetric, deadline: float) -> None:
        """Run ``metric``, failing it if the invocation budget is spent.

        Every path is bounded, not just the serialised one: a metric's own
        timeout is METRIC_REQUEST_TIMEOUT (55s), which alone exceeds the
        budget and the function's maxDuration. Whichever expires first wins,
        so no single stuck endpoint can cost the round its Grafana push.

        A metric cancelled mid-flight is marked failed — it genuinely timed
        out. A metric the budget starved before it even started emits nothing
        instead: with no values it is skipped at push time and reads as "no
        data" in Grafana, not as a provider failure it did not cause.
        """
        remaining: float = deadline - time.monotonic()
        if remaining <= 0:
            logging.warning(
                "Measurement budget exhausted before metric started: "
                f"{metric.labels.get_prometheus_labels()}"
            )
            return
        try:
            await asyncio.wait_for(metric.collect_metric(), timeout=remaining)
        except asyncio.TimeoutError:
            metric.mark_failure()
            metric.handle_error(
                TimeoutError("Measurement budget exhausted before metric completed")
            )

    @staticmethod
    async def _collect_one(
        metric: BaseMetric, gate: asyncio.Semaphore, deadline: float
    ) -> None:
        """Run one metric, serialising it behind ``gate`` if it is timed.

        Exempt metrics skip the gate but keep the deadline — they run
        concurrently, and the round still waits on them, so an unbounded one
        would blow the budget just as surely as a serialised one.
        """
        if not metric.serialise_measurement:
            await MetricsHandler._run_within_budget(metric, deadline)
            return

        async with gate:
            await MetricsHandler._run_within_budget(metric, deadline)

    def _create_provider_metrics(
        self,
        provider: dict[str, Any],
        config: dict[str, Any],
        state_data: dict[str, Any],
    ) -> list[BaseMetric]:
        """Create all metric instances for a single provider."""
        metric_config = MetricConfig(
            timeout=self.grafana_config.metric_request_timeout,
            max_latency=self.grafana_config.metric_max_latency,
            endpoints=None,  # Will be set in factory
            extra_params={"tx_data": provider.get("data")},
        )

        return MetricFactory.create_metrics(
            blockchain_name=self.blockchain,
            metrics_handler=self,
            config=metric_config,
            provider=provider["name"],
            source_region=self.grafana_config.current_region,
            target_region=config.get("region", "default"),
            ws_endpoint=provider.get("websocket_endpoint"),
            http_endpoint=provider.get("http_endpoint"),
            tx_endpoint=provider.get("tx_endpoint"),
            state_data=state_data,
        )

    async def _head_snapshot(
        self,
        rpc_providers: Sequence[dict[str, Any]],
        config: dict[str, Any],
        deadline: float,
    ) -> None:
        """Read every provider's head at the same moment and record block lag.

        Emits ``block_lag`` (blocks behind the highest head) for providers that
        answered and ``head_answered`` (1 or 0) for every provider asked. Skipped
        without emitting anything if the round budget can't fit it, so a short
        round reads as "no data", not as providers that failed to answer.
        """
        cfg = MetricsServiceConfig
        query = self.head_query
        if query is None:
            return
        endpoints = {
            str(p["name"]): p["http_endpoint"]
            for p in rpc_providers
            if isinstance(p.get("http_endpoint"), str) and p.get("name")
        }
        if len(endpoints) < 2:
            return
        if deadline - time.monotonic() < cfg.HEAD_SNAPSHOT_MAX_SECONDS:
            logging.warning("Skipping the head snapshot: not enough budget left")
            return
        failures: dict[str, collections.Counter[str]] = {}
        try:
            readings = await asyncio.wait_for(
                read_heads(
                    endpoints,
                    query,
                    samples=cfg.HEAD_SNAPSHOT_SAMPLES,
                    interval=cfg.HEAD_SNAPSHOT_INTERVAL,
                    timeout=cfg.HEAD_SNAPSHOT_REQUEST_TIMEOUT,
                    failures=failures,
                ),
                timeout=cfg.HEAD_SNAPSHOT_MAX_SECONDS,
            )
        except asyncio.TimeoutError:
            logging.warning("Head snapshot ran out of time; no block lag this round")
            return
        if failures:
            logging.warning(
                f"Head snapshot misses for {self.blockchain}: "
                + "; ".join(
                    f"{name}: " + ", ".join(f"{r} x{n}" for r, n in c.items())
                    for name, c in failures.items()
                )
            )
        lags = block_lags(readings, cfg.HEAD_SNAPSHOT_MIN_ANSWERS)
        metric_config = MetricConfig(
            timeout=self.grafana_config.metric_request_timeout,
            max_latency=self.grafana_config.metric_max_latency,
        )
        for name in endpoints:
            answered = name in lags
            record = HeadSnapshotRecord(
                self,
                f"{cfg.METRIC_PREFIX}response_latency_seconds",
                MetricLabels(
                    source_region=str(self.grafana_config.current_region),
                    target_region=config.get("region", "default"),
                    blockchain=self.blockchain,
                    provider=name,
                    api_method=query.method,
                    response_status="success" if answered else "failed",
                ),
                metric_config,
            )
            record.update_metric_value(1 if answered else 0, "head_answered")
            if answered:
                record.update_metric_value(lags[name], "block_lag")

    @staticmethod
    async def _collect_round(
        metrics: Sequence[BaseMetric],
        gate: asyncio.Semaphore,
        deadline: float,
        after_timed: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Run every timed metric of the round, then every gate-exempt one.

        ``after_timed`` runs between the two phases: the head snapshot goes
        there, on its own, so no timed request is in flight while it runs and
        no WebSocket setup stalls the event loop under it.

        Exempt metrics run after the timed ones, not alongside them. Opening a
        secure WebSocket does CPU-bound setup that blocks the event loop, and a
        timed request in flight at that moment would count the stall as
        provider latency. Timed metrics are ordered by provider, so the first
        provider's first timed request would absorb it every round.

        If the timed metrics leave less than ``EXEMPT_PHASE_MIN_SECONDS`` of
        the budget, the exempt ones are skipped for the round and emit nothing.
        """
        timed = [m for m in metrics if m.serialise_measurement]
        exempt = [m for m in metrics if not m.serialise_measurement]
        await MetricsHandler._collect_all(timed, gate, deadline)
        if after_timed is not None:
            await after_timed()
        if not exempt:
            return
        remaining = deadline - time.monotonic()
        if remaining < MetricsServiceConfig.EXEMPT_PHASE_MIN_SECONDS:
            # Emit nothing rather than failures the providers didn't cause.
            logging.warning(
                f"Skipping {len(exempt)} gate-exempt metrics: "
                f"{remaining:.1f}s of the budget left after the timed ones"
            )
            return
        await MetricsHandler._collect_all(exempt, gate, deadline)

    @staticmethod
    async def _collect_all(
        metrics: Sequence[BaseMetric], gate: asyncio.Semaphore, deadline: float
    ) -> None:
        """Run ``metrics`` together; log any that crash instead of losing them."""
        results = await asyncio.gather(
            *(MetricsHandler._collect_one(m, gate, deadline) for m in metrics),
            return_exceptions=True,
        )
        for metric, result in zip(metrics, results, strict=True):
            if isinstance(result, BaseException):
                logging.error(
                    f"Metric crashed: {metric.labels.get_prometheus_labels()}",
                    exc_info=result,
                )

    async def push_to_grafana(self, metrics_text: str) -> None:
        """Push metrics text to Grafana via HTTP with retry logic.

        Raises:
            RuntimeError: If Grafana settings are missing in production, or
                every attempt failed. The handler turns this into a 500 so a
                lost push shows up as a failed invocation.
        """
        cfg = self.grafana_config
        url, user, api_key = cfg.url, cfg.user, cfg.api_key
        if not (url and user and api_key):
            if os.getenv("VERCEL_ENV") == "production":
                raise RuntimeError("Grafana push settings are not set")
            logging.warning("Grafana push settings are not set, skipping push")
            return

        last_error = ""
        for attempt in range(1, cfg.push_retries + 1):
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        url,
                        headers={
                            "Content-Type": "text/plain",
                            # latin1 matches the encoding aiohttp.BasicAuth used.
                            "Authorization": aiohttp.encode_basic_auth(
                                user, api_key, encoding="latin1"
                            ),
                        },
                        data=metrics_text,
                        timeout=aiohttp.ClientTimeout(total=cfg.push_timeout),
                    ) as response:
                        if response.status in (200, 204):
                            return
                        body = (await response.text())[:200]
                        last_error = f"HTTP {response.status}: {body}"
            except Exception as e:
                last_error = f"{type(e).__name__}: {e}"
            logging.warning(
                f"Grafana push attempt {attempt}/{cfg.push_retries} failed: "
                f"{last_error}"
            )
            if attempt < cfg.push_retries:
                await asyncio.sleep(cfg.push_retry_delay)

        raise RuntimeError(
            f"Grafana push failed after {cfg.push_retries} attempts: {last_error}"
        )

    async def handle(self) -> tuple[str, str]:
        """Main handler for metric collection and pushing."""
        self._instances = []
        try:
            endpoints_json = os.getenv("ENDPOINTS")
            if endpoints_json is None:
                raise ValueError("ENDPOINTS environment variable is not set")
            config = json.loads(endpoints_json)
            MetricFactory._registry.clear()
            MetricFactory.register({self.blockchain: self.metrics})
            rpc_providers = [
                p
                for p in config.get("providers", [])
                if p["blockchain"] == self.blockchain
            ]

            # Budget the whole invocation, not just the measurements: the
            # state fetch shares the same maxDuration, so starting the clock
            # after it would let a slow fetch push the round over the limit.
            deadline: float = (
                time.monotonic() + MetricsServiceConfig.MEASUREMENT_BUDGET_SECONDS
            )

            # The fetch itself is bounded too: unbounded, a hung blob request
            # would run into maxDuration instead of failing cleanly here.
            state_data = await asyncio.wait_for(
                BlockchainState.get_data(self.blockchain),
                timeout=deadline - time.monotonic(),
            )

            # One timed request in flight at a time, across every provider and
            # method, so each measurement reflects the provider rather than how
            # many other requests happened to share the invocation.
            gate = asyncio.Semaphore(1)
            metrics: list[BaseMetric] = []
            for provider in rpc_providers:
                # One provider's bad config must not cost the others the round.
                try:
                    metrics.extend(
                        self._create_provider_metrics(provider, config, state_data)
                    )
                except Exception:
                    logging.error(
                        f"Could not create {self.blockchain} metrics for "
                        f"{provider.get('name')}",
                        exc_info=True,
                    )
            await self._collect_round(
                metrics,
                gate,
                deadline,
                after_timed=lambda: self._head_snapshot(
                    rpc_providers, config, deadline
                ),
            )

            self._emit_block_numbers()
            self._emit_observed_balances()
            self._emit_observed_accounts()
            # After the measurements, so the trace call is never inside a
            # timed window; skipped when there is no Chainstack probe to tag.
            route_instances = self._route_instances()
            if route_instances:
                self._emit_routes(route_instances, await self._fetch_source())

            metrics_text: str = self.get_metrics_text()
            if metrics_text:
                await self.push_to_grafana(metrics_text)
            else:
                logging.warning("Nothing to push to Grafana.")

            return "done", metrics_text

        except Exception as e:
            logging.error(f"Error in {self.blockchain} metrics handler: {e!s}")
            raise


class BaseVercelHandler(BaseHTTPRequestHandler):
    """HTTP handler for Vercel serverless endpoint."""

    # Set by each api/ entry point subclass.
    metrics_handler: ClassVar[MetricsHandler]

    def validate_token(self) -> bool:
        """Return True if the Authorization header matches the CRON_SECRET."""
        auth_token: str | None = self.headers.get("Authorization")
        expected_token: str | None = os.environ.get(
            "CRON_SECRET"
        )  # System env var, standard name
        return auth_token == f"Bearer {expected_token}"

    def do_GET(self) -> None:
        """Handle GET request: authenticate, run metrics, respond with results."""
        skip_auth: bool = os.environ.get("SKIP_AUTH", "false").lower() == "true"
        if not skip_auth and not self.validate_token():
            self.send_response(401)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Unauthorized")
            return

        loop: asyncio.AbstractEventLoop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            _, metrics_text = loop.run_until_complete(self.metrics_handler.handle())
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            response: str = (
                f"{self.metrics_handler.blockchain} metrics collection "
                f"completed\n\nMetrics:\n{metrics_text}"
            )
            self.wfile.write(response.encode("utf-8"))

        except Exception as e:
            self.send_response(500)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(str(e).encode("utf-8"))

        finally:
            loop.close()
