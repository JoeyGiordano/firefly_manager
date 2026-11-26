"""
Manual splits.

Split line amounts are stored as POSITIVE magnitudes (strings); they must sum to
abs(transaction amount). The sign of the transaction decides direction.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

import settings
from processing.models import Transaction
from processing.normalization import money_str, quantize_money

SPLIT_FIELDS = ("amount", "description", "category", "budget", "bill", "tags", "notes")


def blank_split(amount: Decimal | str = "", description: str = "") -> dict:
    return {"amount": str(amount), "description": description, "category": "", "budget": "",
            "bill": "", "tags": [], "notes": ""}


def clean_splits(raw: list) -> list[dict]:
    """Whitelist + type-coerce what the browser sends."""
    out = []
    for item in raw or []:
        s = blank_split()
        for k in SPLIT_FIELDS:
            if k in item:
                s[k] = item[k]
        s["amount"] = str(s["amount"]).strip()
        s["tags"] = [str(t).strip() for t in (s["tags"] or []) if str(t).strip()]
        for k in ("description", "category", "budget", "bill", "notes"):
            s[k] = str(s[k] or "").strip()
        out.append(s)
    return out[: settings.MAX_SPLIT_LINES]


def line_amount(s: dict) -> Decimal | None:
    try:
        v = Decimal(str(s.get("amount", "")).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        return None
    return v if v.is_finite() else None


def allocated(txn: Transaction) -> Decimal:
    return sum((line_amount(s) or Decimal(0) for s in txn.splits), Decimal(0))


def remaining(txn: Transaction) -> Decimal:
    if txn.amount is None:
        return Decimal(0)
    return quantize_money(abs(txn.amount) - allocated(txn))


def is_balanced(txn: Transaction) -> bool:
    return bool(txn.splits) and txn.amount is not None and remaining(txn) == 0


def entries_for(txn: Transaction) -> list[dict]:
    """Entries to send to Firefly: the splits, or one entry for an unsplit transaction."""
    if txn.splits:
        return [{"amount": quantize_money(line_amount(s)),
                 "description": s["description"] or txn.description,
                 "category": s["category"], "budget": s["budget"], "bill": s["bill"],
                 "tags": list(s["tags"]), "notes": s["notes"]} for s in txn.splits]
    return [{"amount": quantize_money(abs(txn.amount)), "description": txn.description,
             "category": txn.category, "budget": txn.budget, "bill": txn.bill,
             "tags": list(txn.tags), "notes": txn.notes}]


def split_summary(txn: Transaction) -> dict:
    return {"allocated": money_str(allocated(txn)), "remaining": money_str(remaining(txn)),
            "balanced": is_balanced(txn)}
