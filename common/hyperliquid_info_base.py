"""Base class for Hyperliquid /info endpoint metrics."""

from typing import Any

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

    def get_endpoint(self) -> str:
        """Turn the chain's EVM endpoint into its /info endpoint."""
        base_endpoint = super().get_endpoint().rstrip("/")
        if base_endpoint.endswith("/info"):
            return base_endpoint
        return f"{base_endpoint.removesuffix('/evm')}/info"
