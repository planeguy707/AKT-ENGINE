"""Typed configuration: config/default.yaml, then an optional overlay, then environment overrides.

Unknown keys are rejected so typos fail loudly at startup instead of silently using defaults.
Secrets never live here; see akt_engine.core.secrets.
"""

import hashlib
import ipaddress
import json
import os
import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from akt_engine.core.errors import ConfigError
from akt_engine.core.ids import ID_PATTERN, SEMVER_PATTERN

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class ApiConfig(StrictModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    allow_remote: bool = False

    @model_validator(mode="after")
    def _refuse_unprotected_remote_bind(self) -> "ApiConfig":
        if not is_loopback(self.host) and not self.allow_remote:
            raise ValueError(
                f"api.host={self.host!r} is not loopback; set api.allow_remote=true only when "
                "the API is reachable exclusively through a private network (WireGuard/Tailscale)"
            )
        return self


class BackendConfig(StrictModel):
    heartbeat_interval_s: float = Field(default=10, gt=0, le=3600)


class LoggingConfig(StrictModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    file_enabled: bool = True


class XConfig(StrictModel):
    mode: Literal["disabled", "manual", "api"] = "disabled"
    monthly_cap_eur: Decimal = Field(default=Decimal("3.00"), ge=0)


class IntelligenceConfig(StrictModel):
    x: XConfig = XConfig()


# Public, unauthenticated Binance market-data hosts. Nothing else may be configured.
MARKET_DATA_HOSTS = {
    "data-api.binance.vision",
    "data-stream.binance.vision",
    "data.binance.vision",
}


class MarketDataConfig(StrictModel):
    enabled: bool = True
    exchange: Literal["binance"] = "binance"
    symbols: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "EURUSDT")
    timeframe: Literal["1h"] = "1h"
    history_start: date = date(2020, 9, 1)
    rest_base_url: str = "https://data-api.binance.vision"
    stream_base_url: str = "wss://data-stream.binance.vision"
    archive_base_url: str = "https://data.binance.vision"
    # Documented limit is 6000 REQUEST_WEIGHT/min per IP; stay well below it.
    max_weight_per_minute: int = Field(default=3000, ge=10, le=6000)
    stale_grace_s: int = Field(default=300, ge=30)
    max_clock_skew_ms: int = Field(default=1000, ge=50)
    live_catchup_max_days: int = Field(default=14, ge=1, le=60)

    @field_validator("symbols")
    @classmethod
    def _symbols(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(set(value)) != len(value):
            raise ValueError("symbols must be non-empty and unique")
        for symbol in value:
            if not re.fullmatch(r"[A-Z0-9]{2,30}", symbol):
                raise ValueError(f"invalid symbol: {symbol!r}")
        return value

    @field_validator("rest_base_url", "stream_base_url", "archive_base_url")
    @classmethod
    def _public_hosts_only(cls, value: str) -> str:
        parsed = urlparse(value)
        if parsed.scheme not in ("https", "wss") or parsed.hostname not in MARKET_DATA_HOSTS:
            raise ValueError(f"not an allowed public market-data endpoint: {value!r}")
        if parsed.path not in ("", "/") or parsed.query or parsed.username:
            raise ValueError(f"base URL must be scheme://host only: {value!r}")
        return value.rstrip("/")


class AktEngineConfig(StrictModel):
    environment: Literal["development", "server"] = "development"
    # Only "paper" exists. There is deliberately no live mode to switch to.
    execution_mode: Literal["paper"] = "paper"
    data_dir: Path = Path("data")
    api: ApiConfig = ApiConfig()
    backend: BackendConfig = BackendConfig()
    logging: LoggingConfig = LoggingConfig()
    intelligence: IntelligenceConfig = IntelligenceConfig()
    market_data: MarketDataConfig = MarketDataConfig()

    @property
    def db_path(self) -> Path:
        return self.data_dir / "akt_engine.db"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()


class StrategyConfig(StrictModel):
    strategy_id: str = Field(pattern=ID_PATTERN)
    # Canonical semver (no leading zeros) so one version has exactly one signal identity.
    version: str = Field(pattern=SEMVER_PATTERN)
    # New strategy versions require human approval until a human promotes them.
    approval: Literal["required", "automated"] = "required"
    params: dict[str, int | float | str | bool] = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def _param_names(cls, value: dict[str, Any]) -> dict[str, Any]:
        for key in value:
            if not re.match(ID_PATTERN, key):
                raise ValueError(f"invalid parameter name: {key!r}")
        return value


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top level must be a mapping, got {type(data).__name__}")
    return data


def _deep_merge(base: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _format_validation_error(source: str, exc: ValidationError) -> str:
    lines = [f"{source}: invalid configuration"]
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"]) or "<root>"
        lines.append(f"  {loc}: {err['msg']}")
    return "\n".join(lines)


def load_config(
    config_dir: Path = DEFAULT_CONFIG_DIR, environ: Mapping[str, str] | None = None
) -> AktEngineConfig:
    env = os.environ if environ is None else environ
    data = _read_yaml(config_dir / "default.yaml")
    sources = [str(config_dir / "default.yaml")]

    overlay_path = Path(env["AKT_ENGINE_CONFIG"]) if env.get("AKT_ENGINE_CONFIG") else None
    if overlay_path is None and (config_dir / "local.yaml").exists():
        overlay_path = config_dir / "local.yaml"
    if overlay_path is not None:
        if not overlay_path.exists():
            raise ConfigError(f"AKT_ENGINE_CONFIG points to a missing file: {overlay_path}")
        data = _deep_merge(data, _read_yaml(overlay_path))
        sources.append(str(overlay_path))

    if env.get("AKT_ENGINE_DATA_DIR"):
        data["data_dir"] = env["AKT_ENGINE_DATA_DIR"]

    try:
        config = AktEngineConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(" + ".join(sources), exc)) from exc

    if not config.data_dir.is_absolute():
        config = config.model_copy(update={"data_dir": config_dir.parent / config.data_dir})
    return config


def load_strategy_configs(directory: Path) -> list[StrategyConfig]:
    configs: list[StrategyConfig] = []
    seen: set[tuple[str, str]] = set()
    for path in sorted(directory.glob("*.yaml")):
        try:
            cfg = StrategyConfig.model_validate(_read_yaml(path))
        except ValidationError as exc:
            raise ConfigError(_format_validation_error(str(path), exc)) from exc
        key = (cfg.strategy_id, cfg.version)
        if key in seen:
            raise ConfigError(f"{path}: duplicate strategy version {key}")
        seen.add(key)
        configs.append(cfg)
    return configs
