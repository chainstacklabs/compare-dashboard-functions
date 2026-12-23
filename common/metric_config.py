"""Configuration classes for metrics."""

import logging
from dataclasses import dataclass, field
from enum import Enum


class MetricLabelKey(Enum):
    """Standard label keys for metric identification."""

    SOURCE_REGION = "source_region"
    TARGET_REGION = "target_region"
    BLOCKCHAIN = "blockchain"
    PROVIDER = "provider"
    API_METHOD = "api_method"
    RESPONSE_STATUS = "response_status"


@dataclass
class EndpointConfig:
    """A provider's HTTP and WebSocket URLs for one chain."""

    main_endpoint: str | None = None
    ws_endpoint: str | None = None


@dataclass
class MetricConfig:
    """Configuration settings for metric collection."""

    timeout: int
    endpoints: EndpointConfig = field(default_factory=EndpointConfig)


@dataclass
class MetricLabel:
    """Single metric label."""

    key: MetricLabelKey
    value: str


class MetricLabels:
    """Collection of metric labels."""

    def __init__(
        self,
        source_region: str,
        target_region: str,
        blockchain: str,
        provider: str,
        api_method: str = "default",
        response_status: str = "pending",
    ) -> None:
        """Initialise the standard set of metric labels for a provider endpoint."""
        self.labels = [
            MetricLabel(MetricLabelKey.SOURCE_REGION, source_region),
            MetricLabel(MetricLabelKey.TARGET_REGION, target_region),
            MetricLabel(MetricLabelKey.BLOCKCHAIN, blockchain),
            MetricLabel(MetricLabelKey.PROVIDER, provider),
            MetricLabel(MetricLabelKey.API_METHOD, api_method),
            MetricLabel(MetricLabelKey.RESPONSE_STATUS, response_status),
        ]

    def get_prometheus_labels(self) -> str:
        """Returns Prometheus formatted labels."""
        return ",".join(f'{label.key.value}="{label.value}"' for label in self.labels)

    def update_label(self, label_name: MetricLabelKey, new_value: str) -> None:
        """Updates existing label value."""
        for label in self.labels:
            if label.key == label_name:
                label.value = new_value
                return
        logging.warning(f"Label '{label_name.value}' not found!")

    def get_label(self, label_name: MetricLabelKey) -> str | None:
        """Returns label value by key."""
        for label in self.labels:
            if label.key == label_name:
                return label.value
        return None

    def require_label(self, label_name: MetricLabelKey) -> str:
        """Returns label value by key, raising if the label is not set."""
        value = self.get_label(label_name)
        if value is None:
            raise ValueError(f"Label {label_name.value} is not set")
        return value
