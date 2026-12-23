"""Metrics collection and processing base class."""

import logging
import traceback
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar

import aiohttp
import websockets
import websockets.exceptions

from common.error_text import error_text, redact_urls
from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from config.defaults import MetricsServiceConfig

if TYPE_CHECKING:
    from common.metrics_handler import MetricsHandler


@dataclass
class MetricValue:
    """Container for a single metric value and its specific labels."""

    value: int | float
    labels: dict[str, str] | None = None
    measurement: str | None = None


class BaseMetric(ABC):
    """Base class for metric collection in single-invocation environments.

    ``serialise_measurement`` opts a metric into the handler's measurement
    gate, which allows only one timed request in flight at a time. Timed
    HTTP metrics report ``response_time - conn_time``; that subtraction
    removes DNS/TCP/TLS setup but *not* event-loop scheduling delay, so
    running many measurements concurrently charges every one of them for
    the others' TLS handshakes and JSON parsing. Serialising is what makes
    the number a property of the provider rather than of the round size.

    Metrics that measure a wall-clock event rather than a request — the
    WebSocket block-arrival metrics — set this to ``False``: they idle for
    seconds waiting on the chain, so ms-scale contention is irrelevant and
    holding the gate would starve the timed metrics. They start only after
    every timed metric of the round has finished, so their connection setup
    never lands inside a timed window (see ``MetricsHandler._collect_round``).
    """

    serialise_measurement: ClassVar[bool] = True

    # Also measure the provider's tx_endpoint, reported as "<provider>_tx".
    probes_tx_endpoint: ClassVar[bool] = False

    # What a probe captured besides its latency. The handler emits what is set.
    _captured_block_number: int | None = None
    _captured_balance: int | None = None
    _old_block_hex: str | None = None
    _captured_account_hash: float | None = None
    _anchor_slot_hex: str | None = None
    _captured_peer_ip: str | None = None
    _captured_conn_time: float | None = None

    def __init__(
        self,
        handler: "MetricsHandler",
        metric_name: str,
        labels: MetricLabels,
        config: MetricConfig,
        state_data: dict[str, Any] | None = None,
    ) -> None:
        """Set up the metric and register it with the handler."""
        self.metric_name: str = metric_name
        self.labels: MetricLabels = labels
        self.config: MetricConfig = config
        self.state_data: dict[str, Any] = state_data or {}
        self.values: dict[str, MetricValue] = {}
        handler._instances.append(self)

    @abstractmethod
    async def collect_metric(self) -> None:
        """Collects metric data."""

    @abstractmethod
    def process_data(self, data: Any) -> int | float:
        """Processes raw data into metric value."""

    def get_influx_format(self) -> list[str]:
        """Returns metrics in Influx line protocol format.

        Per-value labels passed via ``update_metric_value(labels=...)`` are
        appended to the tag line for that ``value_type`` only. Keys that
        collide with an instance-label key or with the reserved
        ``metric_type`` tag are silently dropped — the instance value wins,
        avoiding duplicate tags on the output line.
        """
        if not self.values:
            raise ValueError("No metric values set")

        metrics = []
        base_tags: str = ",".join(
            [f"{label.key.value}={label.value}" for label in self.labels.labels]
        )
        reserved_keys = {label.key.value for label in self.labels.labels} | {
            "metric_type"
        }

        for value_type, metric_value in self.values.items():
            tags: str = base_tags
            if tags:
                tags = f"{base_tags},metric_type={value_type}"
            else:
                tags = f"metric_type={value_type}"

            if metric_value.labels:
                extra = ",".join(
                    f"{k}={v}"
                    for k, v in metric_value.labels.items()
                    if k not in reserved_keys
                )
                if extra:
                    tags = f"{tags},{extra}"

            metric_line: str = metric_value.measurement or self.metric_name
            if tags:
                metric_line += f",{tags}"
            metric_line += f" value={metric_value.value}"

            metrics.append(metric_line)

        return metrics

    def update_metric_value(
        self,
        value: int | float,
        value_type: str = "response_time",
        labels: dict[str, str] | None = None,
        measurement: str | None = None,
    ) -> None:
        """Updates metric value, preserving existing labels if present.

        ``labels`` attaches per-value tags that ``get_influx_format`` appends
        to the output line for this ``value_type`` only. Keys that collide
        with an instance label (``source_region``, ``target_region``,
        ``blockchain``, ``provider``, ``api_method``, ``response_status``)
        or with the reserved ``metric_type`` tag are silently dropped at emit
        time — the instance value wins.

        ``measurement`` emits this value under a different metric name than
        the instance's; it is preserved like ``labels``.

        Raises:
            ValueError: If value is negative.
        """
        if value < 0:
            raise ValueError(
                f"Negative metric value detected: {value} for {value_type} "
                f"in {self.labels.get_prometheus_labels()}"
            )
        if value_type in self.values:
            labels = labels or self.values[value_type].labels
            measurement = measurement or self.values[value_type].measurement
        self.values[value_type] = MetricValue(
            value=value, labels=labels, measurement=measurement
        )

    def mark_success(self) -> None:
        """Sets response status to success."""
        self.labels.update_label(MetricLabelKey.RESPONSE_STATUS, "success")

    def mark_failure(self) -> None:
        """Sets failure status and zeros all existing metric types."""
        self.labels.update_label(MetricLabelKey.RESPONSE_STATUS, "failed")
        value_types = list(self.values.keys())
        for value_type in value_types:
            self.update_metric_value(0, value_type)

    def handle_error(self, error: Exception) -> None:
        """Logs error and sets default value if none exists."""
        if isinstance(error, aiohttp.ClientResponseError):
            status_code: int = error.status
            if status_code in MetricsServiceConfig.IGNORED_HTTP_ERRORS:
                logging.warning(
                    f"Ignoring HTTP error [{status_code}] for "
                    f"{self.labels.get_prometheus_labels()}"
                )
                return  # No sample is written, so this doesn't count as a failure

        if isinstance(error, websockets.exceptions.InvalidStatusCode):
            status_code = error.status_code
            if status_code in MetricsServiceConfig.IGNORED_HTTP_ERRORS:
                logging.warning(
                    f"Ignoring WebSocket connection error [{status_code}] for "
                    f"{self.labels.get_prometheus_labels()}"
                )
                return  # No sample is written, so this doesn't count as a failure

        if not self.values:
            self.update_metric_value(0)

        # The traceback repeats the error text, so it is redacted too.
        details = redact_urls("".join(traceback.format_exception(error)))
        logging.error(
            f"Metric error {self.labels.get_prometheus_labels()}: "
            f"{error_text(error)}\n{details}"
        )
