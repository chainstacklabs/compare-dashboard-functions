"""Vercel cron entry point for Arbitrum metrics collection."""

from common.factory import MetricSpec
from common.head_snapshot import EVM_HEAD
from common.metric_types import (
    EVMBlockNumberLatencyMetric,
    EVMDebugTraceBlockByNumberLatencyMetric,
    EVMDebugTraceTxLatencyMetric,
    EVMTxReceiptLatencyMetric,
)
from common.metrics_handler import BaseVercelHandler, MetricsHandler
from config.defaults import MetricsServiceConfig
from metrics.arbitrum import (
    HTTPAccBalanceLatencyMetric,
    HTTPEthCallLatencyMetric,
    HTTPGetLogsLatencyMetric,
)
from metrics.ethereum import (
    WSBlockLatencyMetric,
)

METRIC_NAME = f"{MetricsServiceConfig.METRIC_PREFIX}response_latency_seconds"

METRICS: list[MetricSpec] = [
    (WSBlockLatencyMetric, METRIC_NAME),
    (EVMBlockNumberLatencyMetric, METRIC_NAME),
    (HTTPEthCallLatencyMetric, METRIC_NAME),
    (HTTPAccBalanceLatencyMetric, METRIC_NAME),
    (EVMDebugTraceBlockByNumberLatencyMetric, METRIC_NAME),
    (EVMDebugTraceTxLatencyMetric, METRIC_NAME),
    (EVMTxReceiptLatencyMetric, METRIC_NAME),
    (HTTPGetLogsLatencyMetric, METRIC_NAME),
]


class handler(BaseVercelHandler):
    """Vercel HTTP handler for Arbitrum metric collection."""

    metrics_handler = MetricsHandler("Arbitrum", METRICS, head_query=EVM_HEAD)
