"""Vercel cron entry point for Robinhood metrics collection."""

from common.factory import MetricSpec
from common.head_snapshot import EVM_HEAD
from common.metrics_handler import BaseVercelHandler, MetricsHandler
from config.defaults import MetricsServiceConfig
from metrics.ethereum import (
    WSBlockLatencyMetric,
)
from metrics.robinhood import (
    HTTPAccBalanceLatencyMetric,
    HTTPBlockNumberLatencyMetric,
    HTTPDebugTraceBlockByNumberLatencyMetric,
    HTTPDebugTraceTxLatencyMetric,
    HTTPEthCallLatencyMetric,
    HTTPGetLogsLatencyMetric,
    HTTPTxReceiptLatencyMetric,
)

METRIC_NAME = f"{MetricsServiceConfig.METRIC_PREFIX}response_latency_seconds"

METRICS: list[MetricSpec] = [
    (WSBlockLatencyMetric, METRIC_NAME),
    (HTTPBlockNumberLatencyMetric, METRIC_NAME),
    (HTTPEthCallLatencyMetric, METRIC_NAME),
    (HTTPAccBalanceLatencyMetric, METRIC_NAME),
    (HTTPDebugTraceBlockByNumberLatencyMetric, METRIC_NAME),
    (HTTPDebugTraceTxLatencyMetric, METRIC_NAME),
    (HTTPTxReceiptLatencyMetric, METRIC_NAME),
    (HTTPGetLogsLatencyMetric, METRIC_NAME),
]


class handler(BaseVercelHandler):
    """Vercel HTTP handler for Robinhood metric collection."""

    metrics_handler = MetricsHandler("Robinhood", METRICS, head_query=EVM_HEAD)
