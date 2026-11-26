"""Logging with secret redaction. Transaction details are never logged by default."""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

import settings

_SECRETS: set[str] = set()
_BEARER = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.I)


def register_secret(value: str | None) -> None:
    if value:
        _SECRETS.add(value)


def redact(text: str) -> str:
    for s in _SECRETS:
        text = text.replace(s, settings.LOG_SECRET_MASK)
    return _BEARER.sub(r"\1" + settings.LOG_SECRET_MASK, text)


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def configure_logging() -> None:
    root = logging.getLogger()
    root.setLevel(settings.LOG_LEVEL)
    if getattr(root, "_firefly_configured", False):
        return
    fmt = logging.Formatter(settings.LOG_FORMAT)
    handlers: list[logging.Handler] = []
    if settings.LOG_TO_CONSOLE:
        handlers.append(logging.StreamHandler())
    if settings.LOG_TO_FILE:
        settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(settings.LOG_FILE, maxBytes=settings.LOG_MAX_BYTES,
                                            backupCount=settings.LOG_BACKUP_COUNT,
                                            encoding="utf-8"))
    for h in handlers:
        h.setFormatter(fmt)
        h.addFilter(RedactFilter())
        root.addHandler(h)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    root._firefly_configured = True  # type: ignore[attr-defined]
