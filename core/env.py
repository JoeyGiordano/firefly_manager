"""Environment loading and secret retrieval (the API token never lives in settings.py)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import settings


def load_env_file(path: Path | None = None) -> None:
    """Minimal .env loader (KEY=VALUE per line). Existing environment wins."""
    path = path or settings.ENV_FILE
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def _keychain_token() -> str | None:
    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-s", settings.KEYCHAIN_SERVICE,
             "-a", settings.KEYCHAIN_ACCOUNT, "-w"],
            capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def get_firefly_token() -> str | None:
    """Return the Firefly personal access token, or None if not configured."""
    if settings.TOKEN_STORAGE == "keychain":
        return _keychain_token()
    load_env_file()
    return os.environ.get(settings.TOKEN_ENV_VAR) or None
