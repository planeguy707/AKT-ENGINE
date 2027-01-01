class AktEngineError(Exception):
    """Base class for all AKT Engine errors."""


class ConfigError(AktEngineError):
    pass


class SecretNotFoundError(AktEngineError):
    pass


class SchemaError(AktEngineError):
    """A message failed schema validation or references an unknown type."""
