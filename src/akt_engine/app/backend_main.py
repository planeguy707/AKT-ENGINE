"""Backend process entry point (akt-engine-backend).

The backend lifecycle runs inside the ASGI lifespan so that shutdown work completes before
uvicorn re-raises the captured Ctrl+C / SIGTERM / Ctrl+Break signal.
"""

import asyncio
import contextlib
import logging
import secrets
import signal
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import FrameType

import uvicorn
from fastapi import FastAPI

from akt_engine.api.app import create_app
from akt_engine.app.backend import Backend
from akt_engine.core.clock import Clock
from akt_engine.core.config import AktEngineConfig, load_config
from akt_engine.core.errors import AktEngineError
from akt_engine.core.logging import configure_logging, register_secret
from akt_engine.core.secrets import SecretStore, secret_store_from_env

log = logging.getLogger(__name__)

API_TOKEN_SECRET = "api_token"  # noqa: S105 - secret store key name, not a secret


def ensure_api_token(store: SecretStore) -> str:
    token = store.get(API_TOKEN_SECRET)
    if not token:
        token = secrets.token_urlsafe(32)
        store.set(API_TOKEN_SECRET, token)
        log.info("generated a new API token in the secret store")
    register_secret(token)
    return token


def build_server(
    config: AktEngineConfig, store: SecretStore, clock: Clock | None = None
) -> tuple[uvicorn.Server, Backend]:
    backend = Backend(config, clock)
    token = ensure_api_token(store)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await backend.start()
        try:
            yield
        finally:
            await backend.stop("shutdown")

    app = create_app(backend.health, token, lifespan)
    server_config = uvicorn.Config(
        app,
        host=config.api.host,
        port=config.api.port,
        lifespan="on",
        log_config=None,
        access_log=False,
    )
    return uvicorn.Server(server_config), backend


def _interrupt(signum: int, frame: FrameType | None) -> None:
    raise KeyboardInterrupt


def main() -> int:
    try:
        config = load_config()
        configure_logging(
            config.logging.level, config.log_dir if config.logging.file_enabled else None
        )
        server, _ = build_server(config, secret_store_from_env())
    except AktEngineError as exc:
        print(f"startup failed: {exc}", file=sys.stderr)
        return 2
    # uvicorn re-raises the stop signal after a graceful shutdown; without this, SIGTERM and
    # Ctrl+Break would hit the default handler and exit non-zero, which service managers
    # treat as a crash.
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _interrupt)
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(server.serve())
    return 0 if server.started else 1


if __name__ == "__main__":
    sys.exit(main())
