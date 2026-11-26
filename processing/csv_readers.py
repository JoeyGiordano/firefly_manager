"""Low-level CSV reading: encoding fallback, header-row detection, row dicts."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

import settings


class SourceFormatError(Exception):
    """The file does not look like the selected source. Always shown to the user."""


@dataclass
class CsvTable:
    headers: list[str]
    rows: list[tuple[int, dict]]                        # (record number, row dict)
    blank_rows: list[int] = field(default_factory=list)
    preamble: list[list[str]] = field(default_factory=list)
    encoding: str = ""
    ragged_rows: list[int] = field(default_factory=list)


def decode_file(path: Path) -> tuple[str, str]:
    raw = Path(path).read_bytes()
    if len(raw) > settings.CSV_MAX_FILE_MB * 1024 * 1024:
        raise SourceFormatError(f"File is larger than {settings.CSV_MAX_FILE_MB} MB.")
    last_err = None
    for enc in settings.CSV_ENCODINGS:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError as e:
            last_err = e
    raise SourceFormatError(f"Could not decode file with any of {settings.CSV_ENCODINGS}: {last_err}")


def _norm(h: str) -> str:
    return " ".join(h.replace("\ufeff", "").split()).casefold()


def find_header_index(records: list[list[str]], required: list[str]) -> int | None:
    want = {_norm(r) for r in required}
    for i, rec in enumerate(records[: settings.CSV_HEADER_SCAN_ROWS]):
        if want <= {_norm(c) for c in rec}:
            return i
    return None


def read_table(path: Path, required_columns: list[str], delimiter: str = ",") -> CsvTable:
    """Read a CSV, locating the header row by its required columns.

    Raises SourceFormatError (with the missing headers named) if not found.
    """
    text, enc = decode_file(path)
    records = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    if not records:
        raise SourceFormatError("The file is empty.")
    idx = find_header_index(records, required_columns)
    if idx is None:
        seen = [c.strip() for c in records[0] if c.strip()]
        have = {_norm(c) for rec in records[: settings.CSV_HEADER_SCAN_ROWS] for c in rec}
        missing = [c for c in required_columns if _norm(c) not in have]
        raise SourceFormatError(
            "This file does not match the selected source. Missing column(s): "
            f"{', '.join(missing) or '(unknown)'}. First row of file: {', '.join(seen[:12])}")
    headers = [h.replace("\ufeff", "").strip() for h in records[idx]]
    table = CsvTable(headers=headers, rows=[], preamble=records[:idx], encoding=enc)
    for n, rec in enumerate(records[idx + 1:], start=1):
        if not any(c.strip() for c in rec):
            table.blank_rows.append(n)
            continue
        if len(table.rows) >= settings.CSV_MAX_ROWS:
            raise SourceFormatError(f"File has more than {settings.CSV_MAX_ROWS} rows.")
        row = {h: (rec[i].strip() if i < len(rec) else "") for i, h in enumerate(headers)}
        if len(rec) > len(headers):          # keep surplus cells instead of dropping them
            for j, extra in enumerate(rec[len(headers):], start=1):
                row[f"(extra column {j})"] = extra.strip()
            table.ragged_rows.append(n)
        elif len(rec) < len(headers):
            table.ragged_rows.append(n)
        table.rows.append((n, row))
    return table


def header_matches(path: Path, required_columns: list[str], delimiter: str = ",") -> bool:
    try:
        read_table(path, required_columns, delimiter)
        return True
    except SourceFormatError:
        return False
