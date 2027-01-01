"""Secret storage. Secrets are never read from YAML config or committed files.

Desktop (Windows): Windows Credential Manager via keyring.
Server (Linux): AKT_ENGINE_SECRET_<NAME> environment variables or systemd credentials
($CREDENTIALS_DIRECTORY/<name>), because keyring is unreliable on headless hosts.
"""

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

from akt_engine.core.errors import ConfigError, SecretNotFoundError

SERVICE_NAME = "akt_engine"
_NAME = re.compile(r"^[a-z0-9_]+$")


def _check_name(name: str) -> None:
    if not _NAME.match(name):
        raise ValueError(f"invalid secret name: {name!r}")


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...


class KeyringSecretStore:
    def get(self, name: str) -> str | None:
        import keyring

        _check_name(name)
        value: str | None = keyring.get_password(SERVICE_NAME, name)
        return value

    def set(self, name: str, value: str) -> None:
        import keyring

        _check_name(name)
        keyring.set_password(SERVICE_NAME, name, value)


class EnvSecretStore:
    """Read-only. Operators provision secrets out of band."""

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._env = os.environ if environ is None else environ

    def get(self, name: str) -> str | None:
        _check_name(name)
        value = self._env.get(f"AKT_ENGINE_SECRET_{name.upper()}")
        if value:
            return value
        cred_dir = self._env.get("CREDENTIALS_DIRECTORY")
        if cred_dir:
            path = Path(cred_dir) / name
            if path.is_file():
                return path.read_text(encoding="utf-8").strip() or None
        return None

    def set(self, name: str, value: str) -> None:
        raise ConfigError(
            f"env secret store is read-only; provision AKT_ENGINE_SECRET_{name.upper()} "
            "or a systemd credential instead"
        )


class MemorySecretStore:
    def __init__(self, initial: Mapping[str, str] | None = None) -> None:
        self._values = dict(initial or {})

    def get(self, name: str) -> str | None:
        _check_name(name)
        return self._values.get(name)

    def set(self, name: str, value: str) -> None:
        _check_name(name)
        self._values[name] = value


def secret_store_from_env(environ: Mapping[str, str] | None = None) -> SecretStore:
    env = os.environ if environ is None else environ
    backend = env.get("AKT_ENGINE_SECRET_BACKEND") or ("keyring" if os.name == "nt" else "env")
    if backend == "keyring":
        return KeyringSecretStore()
    if backend == "env":
        return EnvSecretStore(env)
    raise ConfigError(f"unknown AKT_ENGINE_SECRET_BACKEND: {backend!r} (expected keyring or env)")


def require_secret(store: SecretStore, name: str) -> str:
    value = store.get(name)
    if not value:
        raise SecretNotFoundError(f"secret {name!r} is not configured")
    return value
