"""Central registry: the upload dropdown and the readers both come from settings.SOURCES."""
from __future__ import annotations

from pathlib import Path

import settings
from processing.csv_readers import header_matches
from processing.source_readers import READERS
from processing.source_readers.base import BaseSourceReader


def list_sources(enabled_only: bool = True) -> list[dict]:
    out = []
    for key, cfg in settings.SOURCES.items():
        if enabled_only and not cfg.get("enabled", True):
            continue
        out.append({"key": key, "label": cfg["label"], "institution": cfg.get("institution", ""),
                    "verified_sample": cfg.get("verified_sample", True)})
    return out


def get_source(key: str) -> dict:
    if key not in settings.SOURCES:
        raise KeyError(f"Unknown import source: {key}")
    return settings.SOURCES[key]


def get_reader(key: str) -> BaseSourceReader:
    cfg = get_source(key)
    cls = READERS.get(cfg["reader"])
    if cls is None:
        raise KeyError(f"Reader '{cfg['reader']}' for source '{key}' is not registered.")
    return cls(key, cfg)


def detect_sources(path: Path) -> list[str]:
    """Enabled sources whose required headers are all present in this file."""
    return [s["key"] for s in list_sources()
            if header_matches(path, settings.SOURCES[s["key"]]["required_columns"],
                              settings.SOURCES[s["key"]].get("delimiter", ","))]
