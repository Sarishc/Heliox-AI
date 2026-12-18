"""Local configuration management for ~/.heliox/config.json."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field

_CONFIG_DIR = Path.home() / ".heliox"
_CONFIG_FILE = _CONFIG_DIR / "config.json"
_KEYRING_SERVICE = "heliox-cli"
_KEYRING_KEY = "api_key"
_DEFAULT_API_URL = "https://api.heliox.ai"


class HelioxConfig(BaseModel):
    api_url: str = Field(default=_DEFAULT_API_URL)
    team_id: str = Field(default="")
    email: str = Field(default="")
    team_name: str = Field(default="")
    key_id: str = Field(default="")
    default_output: str = Field(default="table")


def load_config() -> HelioxConfig:
    """Load config from ~/.heliox/config.json, returning defaults if absent."""
    if _CONFIG_FILE.exists():
        try:
            data = json.loads(_CONFIG_FILE.read_text())
            return HelioxConfig(**data)
        except Exception:
            pass
    return HelioxConfig()


def save_config(config: HelioxConfig) -> None:
    """Persist config to ~/.heliox/config.json."""
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _CONFIG_FILE.write_text(json.dumps(config.model_dump(), indent=2))
    _CONFIG_FILE.chmod(0o600)


def get_api_key() -> Optional[str]:
    """The API key: HELIOX_API_KEY, then the OS keyring, then the file used where there is no keyring."""
    env_key = os.environ.get("HELIOX_API_KEY")
    if env_key:
        return env_key
    try:
        import keyring
        key = keyring.get_password(_KEYRING_SERVICE, _KEYRING_KEY)
        if key:
            return key
    except Exception:
        pass
    fallback = _CONFIG_DIR / ".credentials"
    return fallback.read_text().strip() if fallback.exists() else None


def save_api_key(key: str) -> None:
    """Store the API key in the OS keyring, or in a file only this user can read where there is none."""
    fallback = _CONFIG_DIR / ".credentials"
    try:
        import keyring
        keyring.set_password(_KEYRING_SERVICE, _KEYRING_KEY, key)
        fallback.unlink(missing_ok=True)
    except Exception:
        from heliox_cli.output import print_warning

        print_warning(f"This computer has no keyring, so the API key is stored in {fallback}.")
        _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        fallback.unlink(missing_ok=True)
        with os.fdopen(os.open(fallback, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(key)


def delete_api_key() -> None:
    """Remove API key from keyring and fallback file."""
    try:
        import keyring
        keyring.delete_password(_KEYRING_SERVICE, _KEYRING_KEY)
    except Exception:
        pass
    fallback = _CONFIG_DIR / ".credentials"
    if fallback.exists():
        fallback.unlink()


def get_api_url() -> str:
    """Return API URL: HELIOX_API_URL env var > config file > default."""
    env_url = os.environ.get("HELIOX_API_URL")
    if env_url:
        return env_url.rstrip("/")
    return load_config().api_url.rstrip("/")
