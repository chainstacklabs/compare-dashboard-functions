"""Creates the metric instances of one provider."""

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from common.base_metric import BaseMetric
from common.metric_config import EndpointConfig, MetricConfig, MetricLabels

if TYPE_CHECKING:
    from common.metrics_handler import MetricsHandler

MetricSpec = tuple[type[BaseMetric], str]
"""A metric class and the metric name it reports under."""


def create_metrics(
    handler: "MetricsHandler",
    specs: Sequence[MetricSpec],
    provider: dict[str, Any],
    target_region: str,
    timeout: int,
    state_data: dict[str, Any],
) -> list[BaseMetric]:
    """Create every metric in ``specs`` for one ``ENDPOINTS`` provider entry.

    A class with ``probes_tx_endpoint`` also gets an instance for the provider's
    ``tx_endpoint``, if it has one, reported as ``<name>_tx``.
    """
    name = provider["name"]
    http_endpoint = provider.get("http_endpoint")
    ws_endpoint = provider.get("websocket_endpoint")
    tx_endpoint = provider.get("tx_endpoint")

    metrics: list[BaseMetric] = []
    for metric_class, metric_name in specs:
        targets = [(name, http_endpoint)]
        if metric_class.probes_tx_endpoint and tx_endpoint:
            targets.append((f"{name}_tx", tx_endpoint))
        for label, endpoint in targets:
            metrics.append(
                metric_class(
                    handler=handler,
                    metric_name=metric_name,
                    labels=MetricLabels(
                        source_region=str(handler.grafana_config.current_region),
                        target_region=target_region,
                        blockchain=handler.blockchain,
                        provider=label,
                    ),
                    config=MetricConfig(timeout, EndpointConfig(endpoint, ws_endpoint)),
                    state_data=state_data,
                )
            )
    return metrics
