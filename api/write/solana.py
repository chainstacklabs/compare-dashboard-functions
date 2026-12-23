"""Vercel cron entry point for Solana transaction landing rate metrics."""

import os

from common.factory import MetricSpec
from common.metrics_handler import BaseVercelHandler, MetricsHandler
from config.defaults import MetricsServiceConfig
from metrics.solana_landing_rate import SolanaLandingMetric

METRIC_NAME = f"{MetricsServiceConfig.METRIC_PREFIX}transaction_landing_latency"
ALLOWED_REGIONS = {"fra1"}

# Run from one region only: every run sends a paid transaction.
METRICS: list[MetricSpec] = (
    [(SolanaLandingMetric, METRIC_NAME)]
    if os.getenv("VERCEL_REGION") in ALLOWED_REGIONS
    else []
)


class handler(BaseVercelHandler):
    """Vercel HTTP handler for Solana landing rate metric collection."""

    metrics_handler = MetricsHandler("Solana", METRICS)
