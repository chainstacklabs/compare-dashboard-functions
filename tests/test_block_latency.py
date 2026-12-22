"""Self-check for block arrival latency: python tests/test_block_latency.py

Fails if a block that reaches the probe slightly before its own header
timestamp is reported as an error instead of latency 0, or if a block far
ahead of its timestamp stops being rejected.
"""

import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from metrics.ethereum import (
    WSBlockLatencyMetric,
    block_arrival_latency,
)

TS = 1_786_000_000


def main() -> None:
    # 1. Far ahead of its timestamp: an error. A fixed 5 s, not the tolerance
    #    constant, so raising the constant that far fails here.
    try:
        block_arrival_latency(TS, datetime.fromtimestamp(TS - 5, timezone.utc))
    except ValueError:
        pass
    else:
        raise AssertionError("a block 5 s ahead of its timestamp was accepted")

    # 2. The metric records an early block as 0 and a normal one as measured.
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
