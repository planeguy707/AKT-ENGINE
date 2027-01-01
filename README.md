# AKT Engine

Multi-agent cryptocurrency trading **research and paper-trading** system.

All financial execution is simulated. This version contains no authenticated exchange access,
no real-money execution and no live-trading switch. See `docs/MASTER_SPEC.md`.

## Quick start (Windows, PowerShell)

```powershell
# one-time: install uv (https://docs.astral.sh/uv/)
uv sync --locked            # create .venv from uv.lock
.\scripts\check.ps1         # ruff + mypy + pytest
uv run akt-engine config check   # validate configuration
uv run akt-engine-backend        # start the backend (Ctrl+C to stop)
```

The backend listens on `127.0.0.1:8765`. `GET /health` requires the bearer token stored in the
secret store under the name `api_token` (generated on first start when the keyring backend is used).

## Documentation

`docs/` is the authoritative source of requirements and design. Start with
`docs/MASTER_SPEC.md`, then `docs/ARCHITECTURE.md` and `docs/ROADMAP.md`.
Current status: `docs/PROGRESS.md`.
