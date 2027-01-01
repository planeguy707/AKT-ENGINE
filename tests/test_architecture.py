"""Architectural and safety rules that must hold in every phase (see docs/ARCHITECTURE.md)."""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "akt_engine"

# Which akt_engine packages each package may import. Packages not listed get DEFAULT_ALLOWED.
# "app" is the composition root and may import anything.
ALLOWED: dict[str, set[str] | None] = {
    "core": set(),
    "contracts": {"core"},
    # Market data owns candle persistence and publishes closed-bar events.
    "market_data": {"core", "contracts", "storage", "bus"},
    "app": None,
}
DEFAULT_ALLOWED = {"core", "contracts"}

FORBIDDEN_THIRD_PARTY = {
    # Vendor AI SDKs: agents talk to models only through akt_engine.ai_gateway adapters (httpx).
    "anthropic",
    "openai",
    "xai_sdk",
    "ollama",
    "google.generativeai",
    # Exchange trading libraries: no authenticated exchange access in this version.
    "binance",
    "ccxt",
}

# Authenticated / account / order endpoints of Binance. None may appear in source code.
FORBIDDEN_SOURCE_PATTERNS = [
    r"X-MBX-APIKEY",
    r"/api/v3/order",
    r"/api/v3/account",
    r"/api/v3/myTrades",
    r"/sapi/",
    r"signature=",
]

ALLOWED_MARKET_HOSTS = {
    "data-api.binance.vision",
    "data-stream.binance.vision",
    "data.binance.vision",
}


def _python_files() -> list[Path]:
    return sorted(SRC.rglob("*.py"))


def _imports(path: Path) -> list[tuple[str, int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                found.append((f"<relative:{node.module}>", node.lineno))
            elif node.module:
                found.append((node.module, node.lineno))
    return found


def test_module_boundaries() -> None:
    violations: list[str] = []
    for path in _python_files():
        rel = path.relative_to(SRC)
        if len(rel.parts) < 2:
            continue  # akt_engine/__init__.py
        package = rel.parts[0]
        allowed = ALLOWED.get(package, DEFAULT_ALLOWED)
        for module, line in _imports(path):
            if module.startswith("<relative"):
                violations.append(f"{rel}:{line} relative import (use akt_engine.* imports)")
                continue
            parts = module.split(".")
            if parts[0] != "akt_engine" or len(parts) == 1 or allowed is None:
                continue
            target = parts[1]
            if target != package and target not in allowed:
                violations.append(f"{rel}:{line} {package} must not import akt_engine.{target}")
    assert violations == []


def test_no_forbidden_third_party_imports() -> None:
    violations = [
        f"{path.relative_to(SRC)}:{line} imports {module}"
        for path in _python_files()
        for module, line in _imports(path)
        if any(module == f or module.startswith(f + ".") for f in FORBIDDEN_THIRD_PARTY)
    ]
    assert violations == []


def test_no_authenticated_exchange_endpoints() -> None:
    violations = [
        f"{path.relative_to(SRC)} contains {pattern!r}"
        for path in _python_files()
        for pattern in FORBIDDEN_SOURCE_PATTERNS
        if re.search(pattern, path.read_text(encoding="utf-8"))
    ]
    assert violations == []


def test_market_data_hosts_are_allowlisted() -> None:
    """Any https/wss URL literal under market_data must use an allowlisted public host."""
    host_re = re.compile(r"""https?://([A-Za-z0-9.-]+)|wss://([A-Za-z0-9.-]+)""")
    violations: list[str] = []
    for path in (SRC / "market_data").rglob("*.py"):
        for match in host_re.finditer(path.read_text(encoding="utf-8")):
            host = match.group(1) or match.group(2)
            if host not in ALLOWED_MARKET_HOSTS:
                violations.append(f"{path.relative_to(SRC)}: {host}")
    assert violations == []


SECRET_PATTERNS = {
    "telegram bot token": r"\b\d{8,10}:[A-Za-z0-9_-]{35}\b",
    "anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{20,}",
    "openai-style key": r"\bsk-[A-Za-z0-9]{32,}",
    "xai key": r"\bxai-[A-Za-z0-9]{32,}",
    "aws access key": r"\bAKIA[0-9A-Z]{16}\b",
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
}
SKIP_DIRS = {
    ".git",
    ".venv",
    "data",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    ".hypothesis",
    "node_modules",
}


def _repo_text_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        if path.is_file() and path != Path(__file__) and path.stat().st_size < 2_000_000:
            files.append(path)
    return files


def test_no_secrets_in_repository() -> None:
    hits: list[str] = []
    for path in _repo_text_files():
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits.extend(
            f"{path.relative_to(ROOT)}: {name}"
            for name, pattern in SECRET_PATTERNS.items()
            if re.search(pattern, content)
        )
    assert hits == []


@pytest.mark.parametrize("entry", [".env", "data/", "config/local.yaml", "*.db"])
def test_gitignore_protects_private_files(entry: str) -> None:
    lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert entry in lines
