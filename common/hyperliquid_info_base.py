"""Base class for Hyperliquid /info endpoint metrics."""

from typing import Any

import aiohttp

from common.metric_types import HttpCallLatencyMetricBase


class HyperliquidInfoMetricBase(HttpCallLatencyMetricBase):
    """Base class for Hyperliquid /info endpoint latency metrics.

    Handles request configuration, state validation, and response time
    measurement for Hyperliquid info API endpoints.
    """

    def _build_base_request(self) -> dict[str, Any]:
        """Override to build Hyperliquid-specific request payload."""
        return {"type": self.method, **self.get_params_from_state(self.state_data)}

    @staticmethod
    def get_params_from_state(state_data: dict[str, Any]) -> dict[str, str]:
        """Get parameters from state data. Override in subclasses if needed."""
        return {}

    def get_info_endpoint(self) -> str:
        """Transform EVM endpoint to info endpoint."""
        base_endpoint: str = self.get_endpoint().rstrip("/")

        if base_endpoint.endswith("/info"):
            return base_endpoint

        if base_endpoint.endswith("/evm"):
            base_endpoint = base_endpoint[:-4]

        return f"{base_endpoint}/info"

    async def _send_request(
        self, session: aiohttp.ClientSession, endpoint: str
    ) -> aiohttp.ClientResponse:
        """Override to use Hyperliquid info endpoint and request format."""
        info_endpoint: str = self.get_info_endpoint()
        return await session.post(
            info_endpoint,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
            json=self._base_request,
        )
