"""Hyperliquid (HyperEVM) metric classes: the contracts and addresses its probes read.

For Hyperliquid Info API metrics (clearinghouseState, openOrders, etc.),
see metrics.hyperliquid_info module.
"""

from common.metric_types import (
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
)

WHYPE = "0x5555555555555555555555555555555555555555"  # Wrapped HYPE


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for Hyperliquid: Wrapped HYPE totalSupply.

    HyperEVM supports eth_call only at the latest block.
    """

    call_to = WHYPE
    call_data = "0x18160ddd"


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for Hyperliquid (HyperEVM).

    Probes Wrapped HYPE at a historical block from ``state_data["old_block"]``,
    enabling cross-provider Data agreement on the captured balance (emitted as
    ``balance_observed`` by ``MetricsHandler._emit_observed_balances``). Empirical
    re-test 2026-05-19 confirmed dRPC and Alchemy converge byte-for-byte at
    depth; Quicknode's archive is shallow and will show as the outlier.
    """

    probe_address = WHYPE


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for Hyperliquid: all Wrapped HYPE logs (no topic filter)."""

    log_address = WHYPE
