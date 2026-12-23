"""State update handler for blockchain data collection with provider filtering."""

import asyncio
import json
import logging
import os
from http.server import BaseHTTPRequestHandler
from typing import Any

from common.cron_auth import cron_request_authorized
from common.error_text import error_text
from common.state.blob_storage import BlobConfig, BlobStorageHandler
from common.state.blockchain_fetcher import BlockchainDataFetcher
from common.state.blockchain_state import BlockchainState
from common.verify.providers import CHAINSTACK_PROVIDER_NAME
from config.defaults import BlobStorageConfig, MetricsServiceConfig

SUPPORTED_BLOCKCHAINS = list(MetricsServiceConfig.BLOCK_OFFSET_RANGES)
# One region and one provider are enough: every region reads the same state.
ALLOWED_REGIONS = {"fra1"}


class MissingEndpointsError(Exception):
    """Raised when required blockchain endpoints are not found."""

    def __init__(self, missing_chains: set[str]) -> None:
        """Initialise with the set of chains that have no configured endpoint."""
        self.missing_chains = missing_chains
        chains = ", ".join(missing_chains)
        super().__init__(f"Missing Chainstack endpoints for: {chains}")


class StateUpdateManager:
    """Manages the collection, processing, and storage of blockchain state data.

    Orchestrates state retrieval from configured endpoints, handles fallback to
    previous data on errors, and writes the result to blob storage.
    Enforces provider and region filtering to minimise RPC call volume.
    """

    def __init__(self) -> None:
        """Initialise blob storage config from environment variables."""
        store_id = os.getenv("STORE_ID")
        token = os.getenv("VERCEL_BLOB_TOKEN")
        if not store_id or not token:
            raise ValueError("Missing required blob storage configuration")

        self.blob_config = BlobConfig(store_id=store_id, token=token)

    async def _get_chainstack_endpoints(self) -> dict[str, str]:
        """Get Chainstack endpoints for supported blockchains."""
        endpoints = json.loads(os.getenv("ENDPOINTS", "{}"))
        chainstack_endpoints = {}
        missing_chains = set(SUPPORTED_BLOCKCHAINS)

        for provider in endpoints.get("providers", []):
            blockchain = provider["blockchain"].lower()
            if (
                blockchain in SUPPORTED_BLOCKCHAINS
                and provider["name"] == CHAINSTACK_PROVIDER_NAME
                and blockchain not in chainstack_endpoints
            ):
                chainstack_endpoints[blockchain] = provider["http_endpoint"]
                missing_chains.remove(blockchain)

        if missing_chains:
            raise MissingEndpointsError(missing_chains)

        return chainstack_endpoints

    async def _get_previous_data(self) -> dict[str, Any]:
        """Fetch every chain's previous state in one read; {} if the read fails."""
        try:
            state = await BlockchainState.get_all()
        except Exception as e:
            logging.warning(f"Failed to get previous state data: {error_text(e)}")
            return {}
        return {
            chain: state[chain] for chain in SUPPORTED_BLOCKCHAINS if state.get(chain)
        }

    async def _collect_blockchain_data(
        self, providers: dict[str, str], previous_data: dict[str, Any]
    ) -> dict[str, dict[str, Any]]:
        async def fetch_single(
            blockchain: str, endpoint: str
        ) -> tuple[str, dict[str, str]]:
            try:
                fetcher = BlockchainDataFetcher(endpoint)
                data = await asyncio.wait_for(
                    fetcher.fetch_latest_data(blockchain),
                    BlobStorageConfig.STATE_FETCH_DEADLINE,
                )

                # A block can be empty; its number is still fresh, so only the
                # transaction comes from the previous state then.
                tx = data.transaction_id or previous_data.get(blockchain, {}).get("tx")
                if data.block_id and tx:
                    return blockchain, {
                        "block": data.block_id,
                        "tx": tx,
                        "old_block": data.old_block_id,
                    }

                if blockchain in previous_data:
                    logging.warning(f"Using previous data for {blockchain}")
                    return blockchain, previous_data[blockchain]

                logging.warning(f"Returning empty data for {blockchain}")
                return blockchain, {"block": "", "tx": "", "old_block": ""}
            except Exception as e:
                logging.error(f"Failed to fetch {blockchain} data: {error_text(e)}")
                if blockchain in previous_data:
                    logging.warning(f"Using previous data for {blockchain} after error")
                    return blockchain, previous_data[blockchain]
                logging.warning(f"Returning empty data for {blockchain}")
                return blockchain, {"block": "", "tx": "", "old_block": ""}

        tasks = [
            fetch_single(blockchain, endpoint)
            for blockchain, endpoint in providers.items()
        ]
        # fetch_single handles its own errors; anything that still escapes
        # fails the whole update so the previous state blob stays in place.
        results = await asyncio.gather(*tasks)
        return dict(results)

    async def update(self) -> str:
        """Collect fresh blockchain state and persist it to blob storage."""
        if os.getenv("VERCEL_REGION") not in ALLOWED_REGIONS:
            return "Region not authorized for state updates"

        try:
            previous_data = await self._get_previous_data()

            chainstack_endpoints = await self._get_chainstack_endpoints()
            blockchain_data = await self._collect_blockchain_data(
                chainstack_endpoints, previous_data
            )

            blob_handler = BlobStorageHandler(self.blob_config)
            await blob_handler.update_data(blockchain_data)

            return "State updated successfully"

        except MissingEndpointsError as e:
            logging.error(f"Configuration error: {error_text(e)}")
            raise
        except Exception as e:
            logging.error(f"State update failed: {error_text(e)}")
            raise


class handler(BaseHTTPRequestHandler):
    """Vercel HTTP handler for triggering blockchain state updates."""

    def do_GET(self) -> None:
        """Handle GET request: authenticate then run state update."""
        if not cron_request_authorized(self.headers.get("Authorization")):
            self.send_response(401)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Unauthorized")
            return

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            result = loop.run_until_complete(StateUpdateManager().update())
            self.send_response(200)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(result.encode())
        except Exception:
            self.send_response(500)
            self.send_header("Content-type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Internal Server Error")
        finally:
            loop.close()
