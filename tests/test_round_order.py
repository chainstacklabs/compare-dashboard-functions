"""Self-check for a whole probe round: python tests/test_round_order.py

Runs the real MetricsHandler.handle() with fake metrics, a fake state fetch
and no Grafana push. Fails if a WebSocket-style (gate-exempt) metric starts
before every timed metric of the round has finished, if exempt metrics stop
running concurrently, if timed metrics overlap or lose their
provider-by-provider order, or if one provider whose metrics cannot be built
stops the others from being measured.
"""

import asyncio
import json
import os
import sys
import time
from itertools import pairwise
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.base_metric import BaseMetric
from common.metric_config import MetricConfig, MetricLabelKey, MetricLabels
from common.metrics_handler import MetricsHandler
from common.state.blockchain_state import BlockchainState

CHAIN = "TestChain"
BROKEN = "P_broken"
LOG: list[tuple[str, str, float, float]] = []  # (kind, provider, start, end)


class FakeMetric(BaseMetric):
    kind = "timed"

    def __init__(
        self,
        handler: MetricsHandler,
        metric_name: str,
        labels: MetricLabels,
        config: MetricConfig,
        **kwargs: Any,
    ) -> None:
        if labels.get_label(MetricLabelKey.PROVIDER) == BROKEN:
            raise ValueError("bad provider config")
        super().__init__(handler, metric_name, labels, config)

    async def collect_metric(self) -> None:
        start = time.monotonic()
        await asyncio.sleep(0.02)
        provider = str(self.labels.get_label(MetricLabelKey.PROVIDER))
        LOG.append((self.kind, provider, start, time.monotonic()))
        self.update_metric_value(0.02)
        self.mark_success()

    def process_data(self, data: Any) -> float:
        return float(data)


class FakeWsMetric(FakeMetric):
    kind = "exempt"
    serialise_measurement = False


async def fake_state(blockchain: str) -> dict[str, Any]:
    return {}


async def no_push(self: MetricsHandler, metrics_text: str) -> None:
    return None


async def main() -> None:
    providers = ["P0", "P1", BROKEN, "P2"]
    os.environ["ENDPOINTS"] = json.dumps(
        {"providers": [{"blockchain": CHAIN.lower(), "name": p} for p in providers]}
    )
    os.environ.pop("VERCEL_ENV", None)
    state: Any = BlockchainState
    state.get_data = staticmethod(fake_state)
    handler_cls: Any = MetricsHandler
    handler_cls.push_to_grafana = no_push

    # Exempt metric listed first, as the WebSocket metric is in api/read.
    handler = MetricsHandler(
        CHAIN, [(FakeWsMetric, "m"), (FakeMetric, "m"), (FakeMetric, "m")]
    )
    await handler.handle()

    timed = [e for e in LOG if e[0] == "timed"]
    exempt = [e for e in LOG if e[0] == "exempt"]
    healthy = ["P0", "P1", "P2"]

    assert len(timed) == 6 and len(exempt) == 3, f"metrics missing: {LOG}"
    assert {e[1] for e in LOG} == set(healthy), "broken provider stopped others"
    assert max(e[3] for e in timed) <= min(e[2] for e in exempt), (
        "an exempt metric started before the timed metrics finished"
    )
    assert max(e[2] for e in exempt) < min(e[3] for e in exempt), (
        "exempt metrics no longer run concurrently"
    )
    spans = sorted((e[2], e[3]) for e in timed)
    assert all(a[1] <= b[0] + 1e-6 for a, b in pairwise(spans)), (
        "timed metrics overlapped"
    )
    order = [e[1] for e in sorted(timed, key=lambda e: e[2])]
    assert order == [p for p in healthy for _ in range(2)], f"order changed: {order}"

    print("OK: a round measures timed metrics in order, then WebSocket ones")


asyncio.run(main())
