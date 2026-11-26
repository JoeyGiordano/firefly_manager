"""Pure parsing / cleaning helpers. No I/O, no Firefly, easy to test."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import settings


class NormalizationError(ValueError):
    pass


def clean_text(value: str | None) -> str:
    """Remove broken-emoji replacement chars / control chars and tidy whitespace."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFC", str(value))
    if settings.CLEAN_REMOVE_REPLACEMENT_CHARS:
        s = s.replace("\ufffd", "")
    if settings.CLEAN_STRIP_CONTROL_CHARS:
        s = "".join(ch for ch in s if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    if settings.CLEAN_COLLAPSE_WHITESPACE:
        s = re.sub(r"\s+", " ", s)
    return s.strip()


_MONEY_JUNK = re.compile(r"[\s$,]")


def parse_money(raw: str | None) -> Decimal:
    """Parse '$1,465.00', '($1465.00)', '-$5', '- $25.00', '+ $25.00', '12.5-'.

    Raises NormalizationError for blanks / garbage. Never uses floats.
    """
    if raw is None or str(raw).strip() == "":
        raise NormalizationError("Amount is blank")
    s = str(raw).strip().replace("\u2212", "-")
    negative = False
    if s.startswith("(") and s.endswith(")"):
        negative, s = True, s[1:-1]
    s = _MONEY_JUNK.sub("", s)
    if s.endswith("-"):
        negative, s = True, s[:-1]
    if s.startswith("-"):
        negative, s = True, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    s = s.replace("USD", "")
    try:
        value = Decimal(s)
    except InvalidOperation:
        raise NormalizationError(f"Could not parse amount: {raw!r}") from None
    if not value.is_finite():
        raise NormalizationError(f"Could not parse amount: {raw!r}")
    if -value.as_tuple().exponent > settings.MAX_AMOUNT_DECIMAL_PLACES_ACCEPTED:
        raise NormalizationError(f"Too many decimal places: {raw!r}")
    return -value if negative else value


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal(settings.MONEY_QUANTUM))


def money_str(value: Decimal | None) -> str:
    return "" if value is None else str(quantize_money(value))


def parse_date(raw: str | None, formats: list[str]) -> date:
    """Try each explicit format in order. No locale guessing."""
    s = (raw or "").strip()
    if not s:
        raise NormalizationError("Date is blank")
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise NormalizationError(f"Could not parse date {raw!r} (tried: {', '.join(formats)})")


def parse_datetime(raw: str | None, formats: list[str], offset_hours: float = 0) -> datetime:
    """Parse a date-time and shift it by `offset_hours` (source-specific rule)."""
    s = (raw or "").strip().rstrip("Z")
    if not s:
        raise NormalizationError("Datetime is blank")
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt) + timedelta(hours=offset_hours)
        except ValueError:
            continue
    raise NormalizationError(f"Could not parse datetime {raw!r}")


def is_valid_iso_date(s: str | None) -> bool:
    try:
        datetime.strptime(s or "", settings.DATE_DISPLAY_FORMAT)
        return True
    except ValueError:
        return False


def make_fingerprint(values: dict, occurrence: int = 0) -> str:
    parts = [str(values.get(f, "")) for f in settings.FINGERPRINT_FIELDS] + [str(occurrence)]
    digest = hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()
    return digest[: settings.FINGERPRINT_HASH_LENGTH]


def file_sha256(path) -> str:
    h = hashlib.new(settings.FILE_HASH_ALGORITHM)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
