"""Arbitrum metric classes: the contracts and addresses its probes read."""

from common.metric_types import (
    ERC20_TRANSFER_TOPIC,
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
)


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for Arbitrum: Aave Pool Addresses Provider query."""

    call_to = "0xa97684ead0e402dC232d5A977953DF7ECBaB3CDb"
    call_data = (
        "0x026b1d5f0000000000000000000000000000000000000000000000000000000000000000"
    )


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for Arbitrum."""

    # WETH — canonical wrap contract on Arbitrum One. Active wraps/unwraps
    # produce frequent balance deltas at the queried historical block.
    probe_address = "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for Arbitrum: USDC transfer logs."""

    log_address = "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"  # USDC on Arbitrum
    log_topics = (ERC20_TRANSFER_TOPIC,)
