"""The single place listing every event payload type the system accepts."""

from nexus.contracts.events import EventPayload, EventRegistry
from nexus.contracts.market import MarketBarClosed, MarketDataStale
from nexus.contracts.system import SystemStarted, SystemStopped

ALL_PAYLOAD_TYPES: tuple[type[EventPayload], ...] = (
    SystemStarted,
    SystemStopped,
    MarketBarClosed,
    MarketDataStale,
)


def default_registry() -> EventRegistry:
    registry = EventRegistry()
    for payload_type in ALL_PAYLOAD_TYPES:
        registry.register(payload_type)
    return registry
