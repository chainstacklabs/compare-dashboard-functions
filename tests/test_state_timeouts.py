"""Self-check for update_state time limits: python tests/test_state_timeouts.py

Fails if a node that never answers can hold update_state: each RPC request
must give up after STATE_RPC_TIMEOUT, and each chain must fall back to its
previous state after STATE_FETCH_DEADLINE. Runs offline against a local
server that never replies; the limits are shrunk to fractions of a second.
"""

import asyncio
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.support.update_state import StateUpdateManager
from common.state.blockchain_fetcher import BlockchainDataFetcher
from config.defaults import BlobStorageConfig

PREVIOUS = {"ethereum": {"block": "0x1", "tx": "0x2", "old_block": "0x0"}}


async def main() -> None:
    async def never_reply(_r: asyncio.StreamReader, _w: asyncio.StreamWriter) -> None:
        await asyncio.sleep(3600)

    server = await asyncio.start_server(never_reply, "127.0.0.1", 0)
    url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    os.environ.update(STORE_ID="test-store", VERCEL_BLOB_TOKEN="test-token")

    # Each request times out: 3 attempts x 0.3 s, no delay between them.
    BlobStorageConfig.STATE_RPC_TIMEOUT = 0.3
    fetcher = BlockchainDataFetcher(url)
    fetcher._retry_delay = 0
    start = time.monotonic()
    data = await asyncio.wait_for(fetcher.fetch_latest_data("ethereum"), 5)
    rpc = time.monotonic() - start
    assert not data.block_id and rpc < 2, f"RPC timeout not applied ({rpc:.1f}s)"

    # The per-chain deadline wins even when a request would wait much longer.
    BlobStorageConfig.STATE_RPC_TIMEOUT = 100
    BlobStorageConfig.STATE_FETCH_DEADLINE = 0.5
    manager = StateUpdateManager()
    start = time.monotonic()
    result = await asyncio.wait_for(
        manager._collect_blockchain_data({"ethereum": url}, PREVIOUS), 5
    )
    deadline = time.monotonic() - start
    assert result == PREVIOUS and deadline < 2, f"no fallback ({deadline:.1f}s)"

    server.close()
    print(
        f"OK: silent node gives up in {rpc:.1f}s, chain falls back in {deadline:.1f}s"
    )


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)  # failures log by design
    asyncio.run(main())
