"""
Normalized transaction model.

Four layers of data are kept apart so nothing is overwritten silently:
  source_row   original CSV values (never edited)
  normalized   values after parsing/cleaning (snapshot at import time)
  suggestions  what Python proposed (with reasons)
  top-level    the *current* values (suggested or user-edited); field_origin says which
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from decimal import Decimal
from typing import Any

import settings


@dataclass
class Message:
    level: str                   # error | warning | info
    code: str
    text: str
    field: str | None = None     # which editor field it relates to
    clears_on: str | None = None # edit of this field removes the message (static flags)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Transaction:
    # identity / provenance
    id: str = ""
    batch_id: str = ""
    seq: int = 0
    source_key: str = ""
    filename: str = ""
    row_number: int = 0
    source_row: dict = field(default_factory=dict)
    source_extra: dict = field(default_factory=dict)   # e.g. balance, funding source
    external_id: str = ""
    source_type: str = ""                                # bank "Transaction Type"
    imported_at: str = ""
    generated: bool = False                              # created by the app (Venmo funding)
    # core values
    date: str = ""                # ISO yyyy-mm-dd
    time: str = ""                # HH:MM:SS or ""
    posted_date: str = ""
    amount: Decimal | None = None # signed: negative = money leaving the account
    currency: str = settings.PRIMARY_CURRENCY
    description: str = ""
    merchant: str = ""
    source_category: str = ""
    source_subcategory: str = ""
    # firefly-facing values
    txn_type: str = ""
    account_id: str = ""          # the user's asset account this row belongs to
    counterparty: str = ""        # expense destination / income source name
    other_account_id: str = ""    # transfers: the other asset account
    flip_direction: bool = False  # transfers: swap the direction implied by the sign
    category: str = ""
    budget: str = ""
    bill: str = ""
    tags: list = field(default_factory=list)
    notes: str = ""
    reimbursement: bool = False
    splits: list = field(default_factory=list)   # [{amount(str,+), description, category, ...}]
    reviewed: bool = False
    excluded: bool = False
    # enrichment
    hints: dict = field(default_factory=dict)        # reader-provided suggestions
    suggestions: dict = field(default_factory=dict)
    field_origin: dict = field(default_factory=dict) # field -> source|suggested|user
    normalized: dict = field(default_factory=dict)
    fingerprint: str = ""
    flags: list = field(default_factory=list)        # static analysis messages
    messages: list = field(default_factory=list)     # recomputed validation messages

    # ── serialization ──────────────────────────────────────────────────────
    def to_dict(self) -> dict:
        d = asdict(self)
        d["amount"] = None if self.amount is None else str(self.amount)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Transaction":
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in d.items() if k in known}
        amt = data.get("amount")
        data["amount"] = Decimal(amt) if amt not in (None, "") else None
        return cls(**data)

    # ── helpers ────────────────────────────────────────────────────────────
    @property
    def all_messages(self) -> list[dict]:
        return list(self.flags) + list(self.messages)

    def add_flag(self, level: str, code: str, text: str, field: str | None = None,
                 clears_on: str | None = None) -> None:
        self.flags.append(Message(level, code, text, field, clears_on).to_dict())

    def transfer_endpoints(self) -> tuple[str, str]:
        """(source_account_id, destination_account_id) for a transfer.

        Negative amount => money leaves `account_id`. flip_direction reverses that.
        """
        leaving = (self.amount or Decimal(0)) < 0
        if self.flip_direction:
            leaving = not leaving
        return (self.account_id, self.other_account_id) if leaving \
            else (self.other_account_id, self.account_id)

    def mark_origin(self, name: str, origin: str) -> None:
        self.field_origin[name] = origin
