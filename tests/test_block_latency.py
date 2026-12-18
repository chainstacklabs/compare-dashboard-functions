"""Self-check for block arrival latency: python tests/test_block_latency.py

Fails if a block that reaches the probe slightly before its own header
timestamp is reported as an error instead of latency 0, or if a block far
ahead of its timestamp stops being rejected.
"""

import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from metrics.ethereum import (
    EARLY_BLOCK_TOLERANCE_SECONDS,
    WSBlockLatencyMetric,
    block_arrival_latency,
)

TS = 1_786_000_000


def at(offset: float) -> datetime:
    return datetime.fromtimestamp(TS, timezone.utc) + timedelta(seconds=offset)


def main() -> None:
    # 1. Ordinary arrival after the timestamp.
    assert math.isclose(block_arrival_latency(TS, at(1.25)), 1.25)

    # 2. Slightly early, as Base blocks regularly are: allowed, returned as is.
    assert math.isclose(block_arrival_latency(TS, at(-0.05)), -0.05)
    assert math.isclose(
        block_arrival_latency(TS, at(-EARLY_BLOCK_TOLERANCE_SECONDS)),
        -EARLY_BLOCK_TOLERANCE_SECONDS,
    )

    # 3. Further ahead than the tolerance: still an error.
    try:
        block_arrival_latency(TS, at(-EARLY_BLOCK_TOLERANCE_SECONDS - 0.5))
    except ValueError:
        pass
    else:
        raise AssertionError("a block 1.5 s ahead of its timestamp was accepted")

    # 4. The metric records an early block as 0 and a normal one as measured.
    stub = SimpleNamespace(labels=SimpleNamespace(get_prometheus_labels=lambda: "t"))
    metric = cast(WSBlockLatencyMetric, stub)
    now = time.time()
    early = {"timestamp": hex(math.floor(now) + 1)}  # 0-1 s ahead of now
    late = {"timestamp": hex(math.floor(now) - 5)}
    assert WSBlockLatencyMetric.process_data(metric, early) == 0.0
    assert 5 <= WSBlockLatencyMetric.process_data(metric, late) < 7

    print("OK: early blocks record 0, far-future timestamps still fail")


if __name__ == "__main__":
    main()
