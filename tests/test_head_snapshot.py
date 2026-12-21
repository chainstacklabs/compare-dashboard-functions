"""Self-check for the block lag snapshot: python tests/test_head_snapshot.py

Runs offline against a local HTTP server that plays four providers on a fake
chain producing a block every 100 ms: one in sync, one 5 blocks behind, one
returning a JSON-RPC error and one slower than the request timeout. Fails if
lag depends on the order providers are asked in, if a failed or missing answer
shows up as lag, or if the round runs the snapshot anywhere but between the
timed and the WebSocket metrics.
"""

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.base_metric import BaseMetric
from common.head_snapshot import (
    EVM_HEAD,
    SOLANA_HEAD,
    HeadQuery,
    block_lags,
    read_heads,
)
from common.metric_config import MetricConfig, MetricLabels
from common.metrics_handler import MetricsHandler
from common.state.blockchain_state import BlockchainState
from config.defaults import MetricsServiceConfig

BLOCK_SECONDS = 0.1
T0 = time.monotonic()
EVENTS: list[tuple[str, float]] = []


def head_now() -> int:
    return 1_000_000 + int((time.monotonic() - T0) / BLOCK_SECONDS)


async def rpc(request: web.Request) -> web.Response:
    kind = request.match_info["kind"]
    body = await request.json()
    EVENTS.append(("head", time.monotonic()))
    if kind == "error":
        return web.json_response({"jsonrpc": "2.0", "id": 1, "error": {"code": -1}})
    if kind == "slow":
        await asyncio.sleep(3)
    head = head_now() - (5 if kind == "behind" else 0)
    result: Any = head if body["method"] == "getSlot" else hex(head)
    return web.json_response({"jsonrpc": "2.0", "id": 1, "result": result})


def check_parse() -> None:
    assert HeadQuery.parse("0x10") == 16
    assert HeadQuery.parse(42) == 42
    assert HeadQuery.parse(True) is None
    assert HeadQuery.parse("12") is None
    assert HeadQuery.parse(None) is None
    assert SOLANA_HEAD.request()["params"] == [{"commitment": "confirmed"}]
    assert EVM_HEAD.request()["params"] == []


def check_lag_maths() -> None:
    readings: dict[str, list[int | None]] = {
        "a": [100, 101, 102],
        "b": [98, 99, None],
        "c": [None, None, 90],
        "d": [None, None, None],
    }
    lags = block_lags(readings, min_answers=2)
    assert lags == {"a": 0.0, "b": 2.0}, lags  # c answered once, d never
    # A reading with a single answer has nothing to compare against.
    assert block_lags({"a": [5, 6], "b": [None, None]}, min_answers=1) == {}
    # The median ignores one slow answer.
    assert block_lags({"a": [10, 10, 10], "b": [10, 3, 10]}, 2)["b"] == 0.0


async def check_simultaneous(base: str) -> None:
    endpoints = {
        "in_sync": f"{base}/sync",
        "behind": f"{base}/behind",
        "error": f"{base}/error",
        "slow": f"{base}/slow",
    }
    for order in (list(endpoints), list(reversed(endpoints))):
        readings = await read_heads(
            {k: endpoints[k] for k in order},
            EVM_HEAD,
            samples=3,
            interval=0.2,
            timeout=1.0,
        )
        assert readings["error"] == [None] * 3, readings
        assert readings["slow"] == [None] * 3, readings
        lags = block_lags(readings, min_answers=2)
        # 100 ms blocks: providers read one after another would be blocks apart.
        assert lags.get("in_sync") == 0.0, (order, lags)
        assert lags.get("behind") in (4.0, 5.0, 6.0), (order, lags)
        assert "error" not in lags and "slow" not in lags, lags


class FakeTimed(BaseMetric):
    kind = "timed"

    def __init__(
        self,
        handler: Any,
        metric_name: str,
        labels: MetricLabels,
        config: MetricConfig,
        **kwargs: Any,
    ) -> None:
        super().__init__(handler, metric_name, labels, config)

    async def collect_metric(self) -> None:
        EVENTS.append((self.kind, time.monotonic()))
        await asyncio.sleep(0.02)
        self.update_metric_value(0.02)
        self.mark_success()

    def process_data(self, data: Any) -> float:
        return float(data)


class FakeWs(FakeTimed):
    kind = "exempt"
    serialise_measurement = False


async def fake_state(blockchain: str) -> dict[str, Any]:
    return {}


async def no_push(self: MetricsHandler, metrics_text: str) -> None:
    return None


async def check_round(base: str) -> None:
    providers = {"in_sync": "sync", "behind": "behind", "error": "error"}
    os.environ["ENDPOINTS"] = json.dumps(
        {
            "providers": [
                {"blockchain": "TestChain", "name": n, "http_endpoint": f"{base}/{k}"}
                for n, k in providers.items()
            ]
        }
    )
    os.environ.pop("VERCEL_ENV", None)
    state: Any = BlockchainState
    state.get_data = staticmethod(fake_state)
    handler_cls: Any = MetricsHandler
    handler_cls.push_to_grafana = no_push

    EVENTS.clear()
    handler = MetricsHandler(
        "TestChain", [(FakeWs, "m"), (FakeTimed, "m")], head_query=EVM_HEAD
    )
    _, text = await handler.handle()
    timed = [t for k, t in EVENTS if k == "timed"]
    heads = [t for k, t in EVENTS if k == "head"]
    exempt = [t for k, t in EVENTS if k == "exempt"]
    assert timed and heads and exempt, EVENTS
    assert max(timed) < min(heads) and max(heads) < min(exempt), (
        "the snapshot must run after the timed metrics and before WebSocket ones"
    )
    lines = text.splitlines()
    lag = {
        p: line
        for line in lines
        if "metric_type=block_lag" in line
        for p in providers
        if f"provider={p}," in line
    }
    answered = [line for line in lines if "metric_type=head_answered" in line]
    assert set(lag) == {"in_sync", "behind"}, lines
    assert (
        " value=0.0 " in lag["in_sync"]
        and "api_method=eth_blockNumber" in lag["in_sync"]
    )
    assert "response_status=success" in lag["behind"]
    assert len(answered) == 3, answered
    error_line = next(line for line in answered if "provider=error," in line)
    assert "response_status=failed" in error_line and " value=0 " in error_line

    # Not enough budget left: the snapshot emits nothing at all.
    saved = MetricsServiceConfig.MEASUREMENT_BUDGET_SECONDS
    MetricsServiceConfig.MEASUREMENT_BUDGET_SECONDS = 5
    try:
        _, text = await MetricsHandler(
            "TestChain", [(FakeTimed, "m")], head_query=EVM_HEAD
        ).handle()
    finally:
        MetricsServiceConfig.MEASUREMENT_BUDGET_SECONDS = saved
    assert "block_lag" not in text and "head_answered" not in text, text

    # Without a head call (the Solana landing probe), no snapshot at all.
    EVENTS.clear()
    _, text = await MetricsHandler("TestChain", [(FakeTimed, "m")]).handle()
    assert not [k for k, _ in EVENTS if k == "head"], EVENTS
    assert "block_lag" not in text and "head_answered" not in text, text


def check_entry_points() -> None:
    """Every read probe takes the chain's head call; the landing probe none."""
    import importlib

    root = Path(__file__).resolve().parents[1]
    for path in sorted((root / "api" / "read").glob("*.py")):
        module = importlib.import_module(f"api.read.{path.stem}")
        query = module.handler.metrics_handler.head_query
        want = "getSlot" if path.stem == "solana" else "eth_blockNumber"
        assert query is not None and query.method == want, (path.stem, query)
    write = importlib.import_module("api.write.solana")
    assert write.handler.metrics_handler.head_query is None, "landing probe"


async def main() -> None:
    check_parse()
    check_lag_maths()
    check_entry_points()
    app = web.Application()
    app.router.add_post("/{kind}", rpc)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    base = f"http://127.0.0.1:{port}"
    try:
        await check_simultaneous(base)
        await check_round(base)
    finally:
        await runner.cleanup()
    print("OK: block lag comes from simultaneous readings; misses are not lag")


asyncio.run(main())
