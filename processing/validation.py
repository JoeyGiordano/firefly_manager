"""
Validation. `validate_transaction` returns the messages for ONE row (errors block
upload, warnings need attention, info explains). It never changes the row.
"""
from __future__ import annotations

from decimal import Decimal

import settings
from firefly.metadata import Metadata
from firefly.transactions import PayloadError, build_group_payload
from processing import split_processing
from processing.models import Message, Transaction
from processing.normalization import is_valid_iso_date


def _m(out: list, level: str, code: str, text: str, field: str | None = None) -> None:
    out.append(Message(level, code, text, field).to_dict())


def _check_refs(out: list, meta: Metadata, *, category="", budget="", bill="", tags=(), prefix="", fprefix=""):
    if category and not meta.category(category):
        _m(out, "error", "unknown_category", f"{prefix}Category '{category}' does not exist in Firefly.", fprefix + "category")
    if budget and not meta.budget(budget):
        _m(out, "error", "unknown_budget", f"{prefix}Budget '{budget}' does not exist in Firefly.", fprefix + "budget")
    if bill and not meta.bill(bill):
        _m(out, "error", "unknown_bill", f"{prefix}Bill '{bill}' does not exist in Firefly.", fprefix + "bill")
    for tag in tags:
        if tag in settings.ALWAYS_ALLOWED_TAGS or settings.ALLOW_NEW_TAGS or meta.tag(tag):
            continue
        _m(out, "error", "unknown_tag", f"{prefix}Tag '{tag}' does not exist in Firefly.", fprefix + "tags")


def validate_transaction(t: Transaction, meta: Metadata) -> list[dict]:
    out: list[dict] = []
    if t.excluded:
        return out

    if not t.date or not is_valid_iso_date(t.date):
        _m(out, "error", "missing_date", "Transaction date is missing or invalid.", "date")
    elif t.date < settings.TRACKING_START_DATE.isoformat():
        _m(out, "warning", "before_tracking_start",
           f"Dated before the tracking start ({settings.TRACKING_START_DATE}).", "date")
    if settings.WARN_ON_MISSING_POSTED_DATE and not t.posted_date:
        _m(out, "warning", "missing_posted_date", "No posted date.", "posted_date")
    if t.amount is None:
        _m(out, "error", "missing_amount", "Amount is missing or invalid.", "amount")
    elif t.amount == 0:
        _m(out, "error", "zero_amount", "Amount is zero; Firefly rejects zero-value transactions.", "amount")
    if not t.description.strip():
        _m(out, "error", "missing_description", "Description is required.", "description")
    elif len(t.description) > settings.FIREFLY_DESCRIPTION_MAX_LENGTH:
        _m(out, "error", "description_too_long",
           f"Description exceeds {settings.FIREFLY_DESCRIPTION_MAX_LENGTH} characters.", "description")

    if t.txn_type not in settings.TRANSACTION_TYPES:
        _m(out, "error", "missing_type", "Choose a transaction type.", "txn_type")
    if not t.account_id:
        _m(out, "error", "missing_account", "Source account is missing.", "account_id")
    elif not meta.account_by_id(t.account_id):
        _m(out, "error", "unknown_account", "Account does not exist in Firefly (or is inactive).", "account_id")

    if t.txn_type == "transfer":
        if not t.other_account_id:
            _m(out, "error", "missing_transfer_account", "Choose the other account for this transfer.", "other_account_id")
        elif not meta.account_by_id(t.other_account_id):
            _m(out, "error", "unknown_account", "Transfer account does not exist in Firefly.", "other_account_id")
        elif t.other_account_id == t.account_id:
            _m(out, "error", "transfer_same_account", "A transfer needs two different accounts.", "other_account_id")
    if t.amount and t.amount != 0:
        if t.txn_type == "expense" and t.amount > 0 and settings.WARN_ON_EXPENSE_POSITIVE_AMOUNT:
            _m(out, "warning", "sign_expense_positive", "Expense with a positive amount (money coming in). Intended?", "txn_type")
        if t.txn_type == "income" and t.amount < 0 and settings.WARN_ON_INCOME_NEGATIVE_AMOUNT:
            _m(out, "warning", "sign_income_negative", "Income with a negative amount (money going out). Intended?", "txn_type")
        if abs(t.amount) >= Decimal(settings.UNUSUAL_AMOUNT_THRESHOLD):
            _m(out, "warning", "unusual_amount", f"Large amount (≥ {settings.UNUSUAL_AMOUNT_THRESHOLD}).", "amount")
    if t.txn_type in ("expense", "income") and settings.WARN_ON_MISSING_COUNTERPARTY and not t.counterparty:
        _m(out, "warning", "no_counterparty", "No payee/source name.", "counterparty")

    # category / budget / bill / tags — whole-row or per split line
    if t.splits:
        if len(t.splits) < settings.MIN_SPLIT_LINES:
            _m(out, "error", "split_too_few", f"A split needs at least {settings.MIN_SPLIT_LINES} lines.", "splits")
        for i, s in enumerate(t.splits, start=1):
            amt = split_processing.line_amount(s)
            if amt is None or amt <= 0:
                _m(out, "error", "split_bad_amount", f"Split line {i} needs an amount greater than zero.", "splits")
            _check_refs(out, meta, category=s["category"], budget=s["budget"], bill=s["bill"],
                        tags=s["tags"], prefix=f"Split {i}: ", fprefix="splits.")
            if settings.WARN_ON_MISSING_CATEGORY and not s["category"] and t.txn_type != "transfer":
                _m(out, "warning", "no_category", f"Split line {i} has no category.", "splits")
        rem = split_processing.remaining(t)
        if rem != 0:
            _m(out, "error", "unbalanced_split", f"Split lines are off by {rem} (must equal the amount).", "splits")
    else:
        _check_refs(out, meta, category=t.category, budget=t.budget, bill=t.bill, tags=t.tags)
        if settings.WARN_ON_MISSING_CATEGORY and not t.category and t.txn_type in ("expense", "income"):
            _m(out, "warning", "no_category", "No category chosen.", "category")
        sug = t.suggestions.get("category", {})
        if (t.field_origin.get("category") == "suggested" and t.category and
                sug.get("confidence", 1) < settings.LOW_CONFIDENCE_THRESHOLD):
            _m(out, "warning", "low_confidence", f"Low-confidence category suggestion ({sug.get('reason', '')}).", "category")

    if t.txn_type in settings.TRANSACTION_TYPES and not any(m["level"] == "error" for m in out):
        try:
            build_group_payload(t, meta)
        except PayloadError as e:
            _m(out, "error", "payload_error", f"Cannot be sent to Firefly: {e}")
    return out


def revalidate(txns: list[Transaction], meta: Metadata) -> None:
    for t in txns:
        t.messages = validate_transaction(t, meta)


def count_levels(t: Transaction) -> dict:
    msgs = [] if t.excluded else t.all_messages
    return {lvl: sum(1 for m in msgs if m["level"] == lvl) for lvl in settings.MESSAGE_LEVELS}
