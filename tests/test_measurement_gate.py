"""Self-check for the measurement gate: python tests/test_measurement_gate.py

Fails if a hung metric can consume the whole round, if a metric the budget
starved before it started gets wrongly reported as a provider failure, if
exempt metrics start without enough budget left, or if one crashing metric
stops the rest of the round. Ordering is covered by tests/test_round_order.py.
"""

import asyncio
import sys
import time
from pathlib import Path
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.base_metric import BaseMetric
from common.metric_config import MetricLabels
from common.metrics_handler import MetricsHandler
from config.defaults import MetricsServiceConfig

WORK = 0.05

Span = tuple[float, float]


class FakeMetric:
    def __init__(
        self, log: list[Span], *, serialise: bool = True, work: float = WORK
    ) -> None:
        self.serialise_measurement = serialise
        self.log = log
        self.work = work
        self.failed = False
        self.labels = MetricLabels(
            source_region="test",
            target_region="test",
            blockchain="test",
            provider="test",
        )

    async def collect_metric(self) -> None:
        start: float = time.monotonic()
        await asyncio.sleep(self.work)
        self.log.append((start, time.monotonic()))

    def mark_failure(self) -> None:
        self.failed = True

    def handle_error(self, error: Exception) -> None:
        pass


async def collect_one(
    metric: FakeMetric, gate: asyncio.Semaphore, deadline: float
) -> None:
    """Adapt FakeMetric (duck-typed, not a BaseMetric subclass) for the gate."""
    await MetricsHandler._collect_one(cast(BaseMetric, metric), gate, deadline)


async def main() -> None:
    # 1. A hung metric burns only the remaining budget and is marked failed;
    #    a metric starved before it even started emits nothing — it must not
    #    read as a provider failure it did not cause.
    hung = FakeMetric([], work=30)
    after = FakeMetric([])
    gate = asyncio.Semaphore(1)
    deadline = time.monotonic() + 0.2
    started = time.monotonic()
    await asyncio.gather(
        collect_one(hung, gate, deadline),
        collect_one(after, gate, deadline),
    )
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"budget not enforced: round took {elapsed:.2f}s"
    assert hung.failed, "hung metric was not marked failed"
    assert not after.failed, "starved metric was wrongly marked as a failure"
    assert not after.log, "starved metric ran despite an exhausted budget"

    # 2. Gate-EXEMPT metrics are bounded by the deadline too. Their own timeout
    #    (METRIC_REQUEST_TIMEOUT, 55s) exceeds the budget, so leaving them
    #    unbounded would blow the function's maxDuration and lose the round.
    hung_ws = FakeMetric([], serialise=False, work=30)
    gate = asyncio.Semaphore(1)
    started = time.monotonic()
    await collect_one(hung_ws, gate, time.monotonic() + 0.2)
    elapsed = time.monotonic() - started
    assert elapsed < 1.0, f"exempt metric ignored the budget: took {elapsed:.2f}s"
    assert hung_ws.failed, "hung exempt metric was not marked failed"

    # 3. A metric that crashes outside its own error handling costs only itself.
    class CrashingMetric(FakeMetric):
        async def collect_metric(self) -> None:
            raise RuntimeError("boom")

    survivor_log: list[Span] = []
    await MetricsHandler._collect_round(
        cast(
            list[BaseMetric],
            [
                CrashingMetric([]),
                FakeMetric(survivor_log),
                CrashingMetric([], serialise=False),
                FakeMetric(survivor_log, serialise=False),
            ],
        ),
        asyncio.Semaphore(1),
        time.monotonic() + 30,
    )
    assert len(survivor_log) == 2, "a crashing metric stopped the others"

    # 4. If the timed metrics leave too little budget, exempt metrics are
    #    skipped, not started and cut off: a probe cut off while waiting for a
    #    block would read as a provider failure the round caused.
    timed_log: list[Span] = []
    late_ws = FakeMetric([], serialise=False)
    await MetricsHandler._collect_round(
        cast(list[BaseMetric], [late_ws, FakeMetric(timed_log)]),
        asyncio.Semaphore(1),
        time.monotonic() + MetricsServiceConfig.EXEMPT_PHASE_MIN_SECONDS - 1,
    )
    assert len(timed_log) == 1, "timed metric did not run"
    assert not late_ws.log, "exempt metric ran without enough budget left"
    assert not late_ws.failed, "skipped exempt metric was marked as a failure"

    print("OK: the budget bounds every metric and a crash costs only itself")


asyncio.run(main())
