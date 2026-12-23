"""Arc metric classes: the contracts and addresses its probes read."""

from common.metric_types import (
    ERC20_TRANSFER_TOPIC,
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
)

# Verified active contracts on Arc mainnet (chain 5042), 2026-09-16.
USDC = "0x3600000000000000000000000000000000000000"  # gas-token predeploy (6 dec)


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for Arc: USDC balanceOf a known holder."""

    call_to = USDC
    # balanceOf a known non-zero USDC holder (address in the data)
    call_data = (
        "0x70a082310000000000000000000000008366a39cc670b4001a1121b8f6a443a643e40951"
    )


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for Arc."""

    # Largest active native-balance holder on Arc; the balance moves on
    # practically every block, so successive cron rounds sample different
    # values rather than a constant.
    probe_address = "0x8366a39cc670b4001a1121b8f6a443a643e40951"


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for Arc: USDC transfer logs."""

    log_address = USDC
    log_topics = (ERC20_TRANSFER_TOPIC,)
