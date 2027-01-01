"""Opt-in: touches the real OS credential store. Run with AKT_ENGINE_TEST_KEYRING=1."""

import contextlib
import os
import sys
import uuid

import pytest

from akt_engine.core.secrets import SERVICE_NAME, KeyringSecretStore

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("AKT_ENGINE_TEST_KEYRING") != "1",
        reason="opt-in: set AKT_ENGINE_TEST_KEYRING=1 to use the real OS credential store",
    ),
]


def test_os_credential_store_roundtrip_with_unique_temporary_credential() -> None:
    import keyring
    from keyring.errors import PasswordDeleteError

    if sys.platform == "win32":
        assert type(keyring.get_keyring()).__name__ == "WinVaultKeyring"

    store = KeyringSecretStore()
    name = f"akt_engine_test_{uuid.uuid4().hex}"
    value = uuid.uuid4().hex + uuid.uuid4().hex
    existing_api_token = store.get("api_token")

    assert store.get(name) is None
    try:
        store.set(name, value)
        assert store.get(name) == value
    finally:
        with contextlib.suppress(PasswordDeleteError):
            keyring.delete_password(SERVICE_NAME, name)

    assert store.get(name) is None
    assert store.get("api_token") == existing_api_token  # real credentials untouched
