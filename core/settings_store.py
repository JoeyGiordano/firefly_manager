"""Database-backed overrides for every uppercase value in settings.py.

settings.py remains the source of defaults; the UI writes overrides here and
`apply_all()` copies the effective values onto the settings module at startup.
The API token is still the one exception (environment / .env / Keychain).
"""
from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from datetime import date
from pathlib import Path

import settings

log = logging.getLogger(__name__)

# Snapshot the code defaults before any override is applied.
DEFAULTS = {k: deepcopy(v) for k, v in vars(settings).items()
            if k.isupper() and not k.startswith("_")}


def _section_map() -> dict[str, tuple[int, str]]:
    """Map a setting name to the numbered section it was declared under."""
    out: dict[str, tuple[int, str]] = {}
    current = (99, "Other")
    path = Path(settings.BASE_DIR) / "settings.py"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        section = re.match(r"^# (\d+)\. (.+?)\s*$", line)
        if section:
            current = (int(section.group(1)), section.group(2))
            continue
        name = re.match(r"^([A-Z][A-Z0-9_]*)\s*=", line)
        if name and name.group(1) in DEFAULTS:
            out[name.group(1)] = current
    return out


SECTIONS = _section_map()


def kind_of(value) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, Path):
        return "path"
    if isinstance(value, date):
        return "date"
    if isinstance(value, dict):
        return "dict"
    if isinstance(value, (list, tuple)):
        return "list" if isinstance(value, list) else "tuple"
    return "str"


def json_safe(value):
    """Turn settings values into JSON-safe values for the browser and SQLite."""
    if isinstance(value, (Path, date)):
        return str(value)
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


def coerce(name: str, value):
    """Validate and convert a UI value using the code default's shape."""
    if name not in DEFAULTS:
        raise KeyError(f"Unknown setting '{name}'.")
    kind = kind_of(DEFAULTS[name])
    if kind in ("list", "dict") and isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ValueError(f"{name} must be valid JSON.") from None
    if kind == "bool":
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "1", "yes", "on"):
                return True
            if low in ("false", "0", "no", "off", ""):
                return False
            raise ValueError(f"{name} must be true or false.")
        return bool(value)
    if kind == "int":
        if isinstance(value, bool):
            raise ValueError(f"{name} must be a whole number.")
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a whole number.") from None
    if kind == "float":
        try:
            return float(str(value).strip())
        except (TypeError, ValueError):
            raise ValueError(f"{name} must be a number.") from None
    if kind == "path":
        return Path(str(value))
    if kind == "date":
        try:
            return date.fromisoformat(str(value).strip())
        except ValueError:
            raise ValueError(f"{name} must be a date in YYYY-MM-DD format.") from None
    if kind == "list":
        if not isinstance(value, list):
            raise ValueError(f"{name} must be a JSON list.")
        return value
    if kind == "tuple":
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{name} must be a JSON list.")
        return tuple(value)
    if kind == "dict":
        if not isinstance(value, dict):
            raise ValueError(f"{name} must be a JSON object.")
        return value
    return str(value)


def apply_all(repo=None) -> None:
    """Copy persisted overrides onto the settings module. Safe to call repeatedly."""
    if repo is None:
        from storage.repository import Repository
        repo = Repository(DEFAULTS["DB_PATH"])
    for name, raw_json in repo.get_setting_overrides().items():
        if name not in DEFAULTS:
            continue
        try:
            setattr(settings, name, coerce(name, json.loads(raw_json)))
        except Exception as e:
            log.warning("Ignoring invalid saved setting %s: %s", name, e)


def all_items(repo) -> list[dict]:
    overrides = repo.get_setting_overrides()
    items = []
    for name in sorted(DEFAULTS, key=lambda n: (*SECTIONS.get(n, (99, "")), n)):
        num, section = SECTIONS.get(name, (99, "Other"))
        items.append({
            "name": name,
            "section": section,
            "section_num": num,
            "kind": kind_of(DEFAULTS[name]),
            "value": json_safe(getattr(settings, name, DEFAULTS[name])),
            "default": json_safe(DEFAULTS[name]),
            "overridden": name in overrides,
        })
    return items


def set_override(repo, name: str, value) -> dict:
    converted = coerce(name, value)
    repo.set_setting_override(name, json.dumps(json_safe(converted)))
    setattr(settings, name, converted)
    return {"name": name, "value": json_safe(converted), "overridden": True}


def reset_override(repo, name: str) -> dict:
    if name not in DEFAULTS:
        raise KeyError(f"Unknown setting '{name}'.")
    repo.delete_setting_override(name)
    value = deepcopy(DEFAULTS[name])
    setattr(settings, name, value)
    return {"name": name, "value": json_safe(value), "overridden": False}


def reset_all(repo) -> int:
    overrides = repo.get_setting_overrides()
    repo.clear_setting_overrides()
    for name, value in DEFAULTS.items():
        setattr(settings, name, deepcopy(value))
    return len(overrides)
