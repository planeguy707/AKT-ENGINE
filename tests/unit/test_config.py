from pathlib import Path

import pytest

from akt_engine.core.config import AktEngineConfig, load_config, load_strategy_configs
from akt_engine.core.errors import ConfigError, SecretNotFoundError
from akt_engine.core.secrets import (
    EnvSecretStore,
    MemorySecretStore,
    require_secret,
    secret_store_from_env,
)

ROOT = Path(__file__).resolve().parents[2]


def _write_config(tmp_path: Path, text: str) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "default.yaml").write_text(text, encoding="utf-8")
    return config_dir


def test_repository_default_config_is_safe() -> None:
    cfg = load_config(ROOT / "config", environ={})
    assert cfg.execution_mode == "paper"
    assert cfg.api.host == "127.0.0.1"
    assert cfg.api.allow_remote is False
    assert cfg.intelligence.x.mode == "disabled"
    assert cfg.data_dir == ROOT / "data"


def test_unknown_key_is_rejected_with_location(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "api:\n  hots: 127.0.0.1\n")
    with pytest.raises(ConfigError, match=r"api\.hots"):
        load_config(config_dir, environ={})


def test_invalid_yaml_is_reported(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "api: [unclosed\n")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(config_dir, environ={})


def test_non_mapping_yaml_is_rejected(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "- a\n- b\n")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(config_dir, environ={})


def test_live_execution_mode_does_not_exist(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "execution_mode: live\n")
    with pytest.raises(ConfigError, match="execution_mode"):
        load_config(config_dir, environ={})


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.10", "akt_engine.example.com"])  # noqa: S104
def test_non_loopback_bind_requires_allow_remote(tmp_path: Path, host: str) -> None:
    config_dir = _write_config(tmp_path, f"api:\n  host: {host}\n")
    with pytest.raises(ConfigError, match="allow_remote"):
        load_config(config_dir, environ={})


def test_remote_bind_allowed_when_explicit(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "api:\n  host: 100.64.0.5\n  allow_remote: true\n")
    assert load_config(config_dir, environ={}).api.host == "100.64.0.5"


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
def test_loopback_hosts_accepted(tmp_path: Path, host: str) -> None:
    config_dir = _write_config(tmp_path, f'api:\n  host: "{host}"\n')
    assert load_config(config_dir, environ={}).api.host == host


def test_overlay_and_env_overrides(tmp_path: Path) -> None:
    config_dir = _write_config(
        tmp_path, "api:\n  port: 9000\nbackend:\n  heartbeat_interval_s: 5\n"
    )
    overlay = tmp_path / "overlay.yaml"
    overlay.write_text("api:\n  port: 9100\n", encoding="utf-8")
    cfg = load_config(
        config_dir, environ={"AKT_ENGINE_CONFIG": str(overlay), "AKT_ENGINE_DATA_DIR": "custom"}
    )
    assert cfg.api.port == 9100
    assert cfg.api.host == "127.0.0.1"  # untouched by overlay merge
    assert cfg.backend.heartbeat_interval_s == 5
    assert cfg.data_dir == tmp_path / "custom"  # relative paths resolve against project root


def test_missing_overlay_is_an_error(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "")
    with pytest.raises(ConfigError, match="missing"):
        load_config(config_dir, environ={"AKT_ENGINE_CONFIG": str(tmp_path / "nope.yaml")})


def test_x_mode_is_validated(tmp_path: Path) -> None:
    config_dir = _write_config(tmp_path, "intelligence:\n  x:\n    mode: scrape\n")
    with pytest.raises(ConfigError, match=r"intelligence\.x\.mode"):
        load_config(config_dir, environ={})


def test_fingerprint_changes_with_config() -> None:
    a = AktEngineConfig()
    b = a.model_copy(update={"api": a.api.model_copy(update={"port": 9999})})
    assert a.fingerprint() != b.fingerprint()
    assert len(a.fingerprint()) == 64


# --- strategy configs --------------------------------------------------------------------


def test_strategy_approval_defaults_to_required(tmp_path: Path) -> None:
    (tmp_path / "ma.yaml").write_text(
        "strategy_id: ma_cross\nversion: 1.0.0\nparams:\n  fast: 10\n  slow: 50\n",
        encoding="utf-8",
    )
    [cfg] = load_strategy_configs(tmp_path)
    assert cfg.approval == "required"
    assert cfg.params == {"fast": 10, "slow": 50}


def test_strategy_invalid_approval_rejected(tmp_path: Path) -> None:
    (tmp_path / "x.yaml").write_text(
        "strategy_id: x\nversion: 1.0.0\napproval: auto\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="approval"):
        load_strategy_configs(tmp_path)


def test_strategy_duplicate_version_rejected(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text("strategy_id: x\nversion: 1.0.0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="duplicate"):
        load_strategy_configs(tmp_path)


# --- secrets -----------------------------------------------------------------------------


def test_env_secret_store_reads_env_and_systemd_credentials(tmp_path: Path) -> None:
    (tmp_path / "telegram_token").write_text("from-credential-file\n", encoding="utf-8")
    store = EnvSecretStore(
        {"AKT_ENGINE_SECRET_API_TOKEN": "from-env", "CREDENTIALS_DIRECTORY": str(tmp_path)}
    )
    assert store.get("api_token") == "from-env"
    assert store.get("telegram_token") == "from-credential-file"
    assert store.get("missing") is None
    with pytest.raises(ConfigError, match="read-only"):
        store.set("api_token", "x")


def test_secret_names_are_validated() -> None:
    with pytest.raises(ValueError):
        MemorySecretStore().get("../etc/passwd")


def test_require_secret() -> None:
    with pytest.raises(SecretNotFoundError):
        require_secret(MemorySecretStore(), "api_token")
    assert require_secret(MemorySecretStore({"api_token": "v"}), "api_token") == "v"


def test_secret_backend_selection() -> None:
    assert isinstance(secret_store_from_env({"AKT_ENGINE_SECRET_BACKEND": "env"}), EnvSecretStore)
    with pytest.raises(ConfigError):
        secret_store_from_env({"AKT_ENGINE_SECRET_BACKEND": "plaintext"})
