"""Vercel cron entry point for Hyperliquid metrics collection."""

from common.factory import MetricSpec
from common.head_snapshot import EVM_HEAD
from common.metric_types import (
    EVMBlockNumberLatencyMetric,
    EVMTxReceiptLatencyMetric,
)
from common.metrics_handler import BaseVercelHandler, MetricsHandler
from config.defaults import MetricsServiceConfig
from metrics.hyperliquid import (
    HTTPAccBalanceLatencyMetric,
    HTTPEthCallLatencyMetric,
    HTTPGetLogsLatencyMetric,
)
from metrics.hyperliquid_info import (
    HTTPClearinghouseStateLatencyMetric,
    HTTPOpenOrdersLatencyMetric,
)

METRIC_NAME = f"{MetricsServiceConfig.METRIC_PREFIX}response_latency_seconds"

METRICS: list[MetricSpec] = [
    (EVMBlockNumberLatencyMetric, METRIC_NAME),
    (HTTPEthCallLatencyMetric, METRIC_NAME),
    (HTTPAccBalanceLatencyMetric, METRIC_NAME),
    (EVMTxReceiptLatencyMetric, METRIC_NAME),
    (HTTPGetLogsLatencyMetric, METRIC_NAME),
    (HTTPClearinghouseStateLatencyMetric, METRIC_NAME),
    (HTTPOpenOrdersLatencyMetric, METRIC_NAME),
]


class handler(BaseVercelHandler):
    """Vercel HTTP handler for Hyperliquid metric collection."""

    metrics_handler = MetricsHandler("Hyperliquid", METRICS, head_query=EVM_HEAD)
