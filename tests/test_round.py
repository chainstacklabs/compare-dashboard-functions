"""Self-check for a probe round: python tests/test_round.py

Fails if timed metrics overlap or lose their provider order, if a WebSocket
style (gate-exempt) metric starts before they finish, if one broken provider,
crashing metric or hung endpoint costs the others more than the budget allows,
or if a metric the round never started is reported as a provider failure.
"""

import asyncio
import json
import logging
import os
import sys
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.base_metric import BaseMetric
from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from common.metrics_handler import MetricsHandler
from common.state.blockchain_state import BlockchainState
from config.defaults import MetricsServiceConfig

LOG: list[tuple[str, str, float, float]] = []  # (class, provider, start, end)


class Timed(BaseMetric):
    work = 0.02

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.provider = self.labels.require_label(MetricLabelKey.PROVIDER)
        if self.provider == "broken":
            raise ValueError("bad provider config")

    async def collect_metric(self) -> None:
        start = time.monotonic()
        await asyncio.sleep(self.work)
        LOG.append((type(self).__name__, self.provider, start, time.monotonic()))

    def process_data(self, data: Any) -> float:
        return float(data)

    @property
    def failed(self) -> bool:
        return self.labels.get_label(MetricLabelKey.RESPONSE_STATUS) == "failed"


class Exempt(Timed):
    serialise_measurement = False


class Hung(Timed):
    work = 30


class HungExempt(Hung):
    serialise_measurement = False


class Crashing(Timed):
    async def collect_metric(self) -> None:
        raise RuntimeError("boom")


def build(metric_class: type[Timed]) -> Timed:
    handler = cast(MetricsHandler, SimpleNamespace(_instances=[]))
    labels = MetricLabels("r", "r", "chain", "P")
    return metric_class(handler, "m", labels, MetricConfig(55))


async def check_order() -> None:
    """Run the real handler; chain names in ENDPOINTS match in any case."""
    providers = ["P0", "P1", "broken", "P2"]
    os.environ["ENDPOINTS"] = json.dumps(
        {"providers": [{"blockchain": "testchain", "name": p} for p in providers]}
    )

    async def fake_state(_: str) -> dict[str, Any]:
        return {}

    state: Any = BlockchainState
    state.get_data = staticmethod(fake_state)
    # The exempt metric is listed first, as the WebSocket metric is in api/read.
    specs = [(cls, "m") for cls in (Exempt, Crashing, Timed, Timed)]
    await MetricsHandler("TestChain", specs).handle()

    timed = sorted((e for e in LOG if e[0] == "Timed"), key=lambda e: e[2])
    exempt = [e for e in LOG if e[0] == "Exempt"]
    assert [e[1] for e in timed] == ["P0", "P0", "P1", "P1", "P2", "P2"], LOG
    assert len(exempt) == 3, LOG
    assert all(a[3] <= b[2] for a, b in pairwise(timed)), "timed metrics overlapped"
    assert timed[-1][3] <= min(e[2] for e in exempt), "exempt metric started early"
    assert max(e[2] for e in exempt) < min(e[3] for e in exempt), (
        "exempt metrics no longer run concurrently"
    )


async def check_budget() -> None:
    """A hung metric fails at the deadline; one never started stays silent."""
    hung, starved, hung_exempt = build(Hung), build(Timed), build(HungExempt)
    LOG.clear()
    start = time.monotonic()
    await MetricsHandler._collect_all(
        [hung, starved, hung_exempt], asyncio.Semaphore(1), start + 0.2
    )
    assert time.monotonic() - start < 1, "the budget does not bound the round"
    assert hung.failed and hung_exempt.failed, "hung metric not marked failed"
    assert not starved.failed and not LOG, "starved metric ran or was marked failed"

    # Too little left for a block to arrive: exempt metrics are skipped.
    timed, late = build(Timed), build(Exempt)
    deadline = time.monotonic() + MetricsServiceConfig.EXEMPT_PHASE_MIN_SECONDS - 1
    await MetricsHandler._collect_round([timed, late], asyncio.Semaphore(1), deadline)
    assert [e[0] for e in LOG] == ["Timed"] and not late.failed, LOG


async def main() -> None:
    await check_order()
    await check_budget()
    print("OK: a round keeps its order and budget, and a failure costs only itself")


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)  # failures log by design
    asyncio.run(main())
