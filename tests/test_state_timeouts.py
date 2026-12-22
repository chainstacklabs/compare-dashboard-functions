"""Self-check for state-update time limits: python tests/test_state_timeouts.py

Fails if a node or blob request that never answers can hold update_state
past its limits: each RPC request must give up after STATE_RPC_TIMEOUT, each
chain's fetch must fall back to its previous state after
STATE_FETCH_DEADLINE, and each blob request must give up after
BLOB_REQUEST_TIMEOUT. Runs offline against a local server that accepts
connections and never replies; the limits are shrunk so it takes seconds.
"""

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable
from pathlib import Path
from typing import Any, TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.support.update_state import StateUpdateManager
from common.state.blob_storage import BlobConfig, BlobStorageHandler
from common.state.blockchain_fetcher import BlockchainDataFetcher
from config.defaults import BlobStorageConfig

T = TypeVar("T")
GUARD = 5.0  # a hung call shows up as a failed check, not a stuck script


async def silent_server() -> tuple[asyncio.Server, str]:
    async def never_reply(_r: asyncio.StreamReader, _w: asyncio.StreamWriter) -> None:
        await asyncio.sleep(3600)

    server = await asyncio.start_server(never_reply, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, f"http://127.0.0.1:{port}"


async def settle(aw: Awaitable[T]) -> T | None:
    """Await ``aw``; its own error (a timeout included) counts as giving up."""
    try:
        return await aw
    except Exception:
        return None


async def timed(what: str, aw: Awaitable[T], limit: float) -> tuple[T | None, float]:
    start = time.monotonic()
    try:
        result = await asyncio.wait_for(settle(aw), GUARD)
    except TimeoutError:
        raise AssertionError(f"{what}: still waiting after {GUARD}s") from None
    elapsed = time.monotonic() - start
    assert elapsed < limit, f"{what}: took {elapsed:.2f}s, limit {limit}s"
    return result, elapsed


async def check_rpc_timeout(url: str) -> float:
    BlobStorageConfig.STATE_RPC_TIMEOUT = 0.3
    fetcher = BlockchainDataFetcher(url)
    fetcher._retry_delay = 0.05
    # 3 attempts x 0.3 s + 2 x 0.05 s
    data, elapsed = await timed("RPC timeout", fetcher.fetch_latest_data("ethereum"), 2)
    assert data is not None and not data.block_id, "silent node should give empty data"
    return elapsed


async def check_fetch_deadline(url: str) -> float:
    BlobStorageConfig.STATE_RPC_TIMEOUT = 100  # only the deadline can stop it
    BlobStorageConfig.STATE_FETCH_DEADLINE = 0.5
    os.environ.update(STORE_ID="test-store", VERCEL_BLOB_TOKEN="test-token")
    previous: dict[str, Any] = {
        "ethereum": {"block": "0x1", "tx": "0x2", "old_block": "0x0"}
    }
    result, elapsed = await timed(
        "fetch deadline",
        StateUpdateManager()._collect_blockchain_data({"ethereum": url}, previous),
        2,
    )
    assert result == previous, f"expected previous state, got {result}"
    return elapsed


async def check_blob_timeout(url: str) -> float:
    BlobStorageConfig.BLOB_REQUEST_TIMEOUT = 0.3
    blob = BlobStorageHandler(BlobConfig(store_id="test-store", token="test-token"))
    _, elapsed = await timed("blob timeout", blob._make_request("GET", url), 1.5)
    return elapsed


async def main() -> None:
    server, url = await silent_server()
    try:
        rpc = await check_rpc_timeout(url)
        deadline = await check_fetch_deadline(url)
        blob = await check_blob_timeout(url)
    finally:
        server.close()
    print(
        f"OK: silent node gives up in {rpc:.1f}s, chain falls back in "
        f"{deadline:.1f}s, blob request gives up in {blob:.1f}s"
    )


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)  # failures log by design
    asyncio.run(main())
