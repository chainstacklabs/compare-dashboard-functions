"""Robinhood (Arbitrum Orbit) metric classes: the contracts its probes read."""

from common.metric_types import (
    ERC20_TRANSFER_TOPIC,
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
)

# Verified active contracts on Robinhood mainnet (chain 4663), 2026-07-20.
USDG = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"  # busiest stablecoin (6 dec)


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for Robinhood: USDG balanceOf a known holder."""

    call_to = USDG
    # balanceOf a known non-zero USDG holder (address in the data)
    call_data = (
        "0x70a082310000000000000000000000008366a39cc670b4001a1121b8f6a443a643e40951"
    )


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for Robinhood."""

    # WETH — most active contract on Robinhood; holds large native balance that
    # changes block to block, so successive cron rounds sample different values.
    probe_address = "0x0bd7d308f8e1639fab988df18a8011f41eacad73"


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for Robinhood: USDG transfer logs."""

    log_address = USDG
    log_topics = (ERC20_TRANSFER_TOPIC,)
