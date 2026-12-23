"""Writes the blockchain state to Vercel Blob Storage."""

import json
import time
from dataclasses import dataclass

import aiohttp

from config.defaults import BlobStorageConfig


@dataclass
class BlobConfig:
    """Configuration for Vercel Blob Storage access."""

    store_id: str
    token: str
    base_url: str = BlobStorageConfig.BLOB_BASE_URL
    filename: str = BlobStorageConfig.BLOB_FILENAME
    folder: str = BlobStorageConfig.BLOB_FOLDER


class BlobStorageHandler:
    """Writes the state blob to Vercel Blob Storage."""

    def __init__(self, config: BlobConfig) -> None:
        """Initialise handler with blob storage config and set auth headers."""
        self.config: BlobConfig = config
        self._headers: dict[str, str] = {
            "Authorization": f"Bearer {config.token}",
            "Content-Type": "application/json",
            "x-store-id": config.store_id,
            "x-add-random-suffix": "false",
            "x-allow-overwrite": "1",
            "x-access": "private",
            "x-cache-control-max-age": "0",
            "x-mime-type": "application/json",
        }

    async def update_data(self, blockchain_data: dict[str, dict[str, str]]) -> None:
        """Overwrite the state blob in place, so readers always find one."""
        data = {**blockchain_data, "updated_at": int(time.time())}
        url = f"{self.config.base_url}/{self.config.folder}/{self.config.filename}"
        timeout = aiohttp.ClientTimeout(total=BlobStorageConfig.BLOB_REQUEST_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.put(
                url, headers=self._headers, data=json.dumps(data)
            ) as resp:
                if resp.status not in (200, 201):
                    text = await resp.text()
                    raise RuntimeError(f"Blob write failed: {resp.status} - {text}")
