"""BNB Smart Chain metric classes: the contracts and addresses its probes read."""

from common.metric_types import (
    ERC20_TRANSFER_TOPIC,
    EVMAccBalanceLatencyMetric,
    EVMEthCallLatencyMetric,
    EVMGetLogsLatencyMetric,
)

# WBNB — canonical wrap contract on BSC.
WBNB = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"


class HTTPEthCallLatencyMetric(EVMEthCallLatencyMetric):
    """eth_call latency for BNB Smart Chain: Aave Pool Addresses Provider query."""

    call_to = "0xff75B6da14FfbbfD355Daf7a2731456b3562Ba6D"
    call_data = (
        "0x026b1d5f0000000000000000000000000000000000000000000000000000000000000000"
    )


class HTTPAccBalanceLatencyMetric(EVMAccBalanceLatencyMetric):
    """eth_getBalance latency for BNB Smart Chain."""

    # WBNB holds 1M+ BNB; active wraps/unwraps produce frequent balance deltas
    # at the old block.
    probe_address = WBNB


class HTTPGetLogsLatencyMetric(EVMGetLogsLatencyMetric):
    """eth_getLogs latency for BNB Smart Chain: Wrapped BNB transfer logs."""

    log_address = WBNB
    log_topics = (ERC20_TRANSFER_TOPIC,)
