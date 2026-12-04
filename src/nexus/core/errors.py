class NexusError(Exception):
    """Base class for all NEXUS errors."""


class ConfigError(NexusError):
    pass


class SecretNotFoundError(NexusError):
    pass


class SchemaError(NexusError):
    """A message failed schema validation or references an unknown type."""
