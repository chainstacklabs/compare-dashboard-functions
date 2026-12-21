"""Simultaneous head readings for block lag.

Timed measurements run one request at a time, provider by provider, so the
block numbers they capture are read seconds apart: on a chain with sub-second
blocks, whichever provider is read last looks like the tip. Block lag is
instead computed from a separate, untimed snapshot taken after the timed
requests: every provider is asked for its head at the same moment, on warm
connections, a few times in a row.

Lag for a provider in one reading is the highest head any provider returned in
that reading minus its own head. A provider's lag for the round is the median
over the readings it answered, so one slow answer does not count. A provider
that answered too few readings gets no lag for the round: a missing answer is
reported as such, never as lag.
"""

import asyncio
import collections
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import aiohttp

from common.base_metric import BaseMetric

if TYPE_CHECKING:
    from common.metric_config import MetricConfig, MetricLabels
    from common.metrics_handler import MetricsHandler


@dataclass(frozen=True)
class HeadQuery:
    """The JSON-RPC call that returns a chain's current head."""

    method: str
    params: tuple[Any, ...] = ()

    def request(self) -> dict[str, Any]:
        """Return the JSON-RPC request body."""
        return {
            "jsonrpc": "2.0",
            "id": 1,
            "method": self.method,
            "params": list(self.params),
        }

    @staticmethod
    def parse(result: Any) -> int | None:
        """Return the head as an int: hex string (EVM) or integer (Solana)."""
        if isinstance(result, bool):
            return None
        if isinstance(result, int):
            return result
        if isinstance(result, str) and result.startswith("0x"):
            try:
                return int(result, 16)
            except ValueError:
                return None
        return None


EVM_HEAD = HeadQuery("eth_blockNumber")
# "confirmed" is the newest slot a supermajority has voted on: close to the tip
# without the forks that "processed" can still roll back.
SOLANA_HEAD = HeadQuery("getSlot", ({"commitment": "confirmed"},))


async def _read_head(
    session: aiohttp.ClientSession, endpoint: str, query: HeadQuery, timeout: float
) -> tuple[int | None, str | None]:
    """Return one provider's head, or None and the reason it failed.

    The reason names the kind of failure only (HTTP status, JSON-RPC error,
    exception class), never the endpoint, which carries the provider's key.
    """
    try:
        async with session.post(
            endpoint,
            json=query.request(),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as response:
            if response.status != 200:
                return None, f"HTTP {response.status}"
            body = await response.json(content_type=None)
    except asyncio.TimeoutError:
        return None, "timeout"
    except Exception as e:
        return None, type(e).__name__
    if not isinstance(body, dict):
        return None, "not a JSON object"
    if "error" in body:
        return None, "JSON-RPC error"
    head = query.parse(body.get("result"))
    return (head, None) if head is not None else (None, "unexpected result")


async def read_heads(
    endpoints: Mapping[str, str],
    query: HeadQuery,
    samples: int,
    interval: float,
    timeout: float,
    failures: dict[str, collections.Counter[str]] | None = None,
) -> dict[str, list[int | None]]:
    """Read every provider's head ``samples`` times, all providers at once.

    One warm-up round opens the connections first and is discarded, so the
    readings that count are not skewed by each provider's TCP and TLS setup.
    If ``failures`` is given, it collects each provider's failure reasons in
    the counted readings.
    """
    names = list(endpoints)
    readings: dict[str, list[int | None]] = {name: [] for name in names}
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(limit=0)
    ) as session:

        async def read_all() -> list[tuple[int | None, str | None]]:
            return await asyncio.gather(
                *(_read_head(session, endpoints[n], query, timeout) for n in names)
            )

        await read_all()
        for i in range(samples):
            if i:
                await asyncio.sleep(interval)
            for name, (head, reason) in zip(names, await read_all(), strict=True):
                readings[name].append(head)
                if reason is not None and failures is not None:
                    failures.setdefault(name, collections.Counter())[reason] += 1
    return readings


def block_lags(
    readings: Mapping[str, Sequence[int | None]], min_answers: int
) -> dict[str, float]:
    """Return each provider's median lag behind the highest head, in blocks.

    A reading counts only if at least two providers answered it: with one
    answer there is nothing to compare against. Providers that answered fewer
    than ``min_answers`` counted readings are left out.
    """
    lags: dict[str, list[int]] = {name: [] for name in readings}
    count = max((len(v) for v in readings.values()), default=0)
    for i in range(count):
        heads = {
            name: values[i]
            for name, values in readings.items()
            if i < len(values) and values[i] is not None
        }
        if len(heads) < 2:
            continue
        top = max(h for h in heads.values() if h is not None)
        for name, head in heads.items():
            if head is not None:
                lags[name].append(top - head)
    return {
        name: float(statistics.median(values))
        for name, values in lags.items()
        if len(values) >= min_answers
    }


class HeadSnapshotRecord(BaseMetric):
    """Carries one provider's snapshot results to the Grafana push.

    Not a measurement: the handler fills in ``block_lag`` and
    ``head_answered`` after the snapshot, and the record goes out with the
    round's other metrics under the same labels.
    """

    serialise_measurement = False

    def __init__(
        self,
        handler: "MetricsHandler",
        metric_name: str,
        labels: "MetricLabels",
        config: "MetricConfig",
    ) -> None:
        """Register the record with the handler so it is pushed."""
        super().__init__(handler, metric_name, labels, config)

    async def collect_metric(self) -> None:
        """Nothing to collect: values are set by the handler."""

    def process_data(self, data: Any) -> float:
        """Return the value unchanged."""
        return float(data)
