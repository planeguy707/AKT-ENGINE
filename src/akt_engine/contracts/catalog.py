"""The single place listing every event payload type the system accepts."""

from akt_engine.contracts.events import EventPayload, EventRegistry
from akt_engine.contracts.market import MarketBarClosed, MarketDataStale
from akt_engine.contracts.system import SystemStarted, SystemStopped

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
