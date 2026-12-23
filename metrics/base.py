"""Base metric classes: the contracts and addresses its probes read."""

from common.metric_types import (
    ERC20_TRANSFER_TOPIC,
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
)

USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"  # USDC on Base


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for Base: USDC balanceOf a known holder."""

    call_to = USDC
    call_data = (
        "0x70a082310000000000000000000000001985ea6e9c68e1c272d8209f3b478ac2fdb25c87"
    )


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for Base."""

    # WETH — canonical OP Stack predeploy on Base. Hundreds of thousands of ETH;
    # active wraps/unwraps make balance vary block to block.
    probe_address = "0x4200000000000000000000000000000000000006"


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for Base: USDC transfer logs."""

    log_address = USDC
    log_topics = (ERC20_TRANSFER_TOPIC,)
