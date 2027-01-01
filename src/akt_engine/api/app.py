import hmac
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, status

from akt_engine.contracts.api import HealthReport

HealthProvider = Callable[[], Awaitable[HealthReport]]
Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_app(health: HealthProvider, token: str, lifespan: Lifespan | None = None) -> FastAPI:
    if len(token) < 32:
        raise ValueError("API token must be at least 32 characters")
    expected = f"Bearer {token}".encode()

    def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
        if authorization is None or not hmac.compare_digest(authorization.encode(), expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid or missing bearer token",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # No interactive docs or schema endpoint: nothing is reachable without the token.
    app = FastAPI(
        title="AKT Engine backend",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        dependencies=[Depends(require_token)],
    )

    @app.get("/health")
    async def get_health() -> HealthReport:
        return await health()

    return app
