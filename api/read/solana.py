"""Vercel cron entry point for Solana metrics collection."""

from common.factory import MetricSpec
from common.head_snapshot import SOLANA_HEAD
from common.metrics_handler import BaseVercelHandler, MetricsHandler
from config.defaults import MetricsServiceConfig
from metrics.solana import (
    HTTPAccountAgreementMetric,
    HTTPGetBalanceLatencyMetric,
    HTTPGetBlockLatencyMetric,
    HTTPGetProgramAccsLatencyMetric,
    HTTPGetRecentBlockhashLatencyMetric,
    HTTPGetTxLatencyMetric,
    HTTPSimulateTxLatencyMetric,
)

METRIC_NAME = f"{MetricsServiceConfig.METRIC_PREFIX}response_latency_seconds"

METRICS: list[MetricSpec] = [
    (HTTPGetRecentBlockhashLatencyMetric, METRIC_NAME),
    (HTTPSimulateTxLatencyMetric, METRIC_NAME),
    (HTTPGetBalanceLatencyMetric, METRIC_NAME),
    (HTTPGetBlockLatencyMetric, METRIC_NAME),
    (HTTPGetTxLatencyMetric, METRIC_NAME),
    (HTTPGetProgramAccsLatencyMetric, METRIC_NAME),
    (HTTPAccountAgreementMetric, METRIC_NAME),
]


class handler(BaseVercelHandler):
    """Vercel HTTP handler for Solana metric collection."""

    metrics_handler = MetricsHandler("Solana", METRICS, head_query=SOLANA_HEAD)
