"""
Translate a reviewed Transaction into a Firefly transaction-group payload.

Only this module knows Firefly's schema. Verify payloads against your installed
Firefly version with a small test batch (see README) — transfers and splits
especially.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import settings
from firefly.metadata import Metadata
from processing import split_processing
from processing.models import Transaction
from processing.normalization import quantize_money


class PayloadError(Exception):
    pass


def _iso(date_str: str, time_str: str) -> str:
    tz = ZoneInfo(settings.TIMEZONE)
    t = time_str or settings.PAYLOAD_DEFAULT_TIME
    return datetime.strptime(f"{date_str} {t}", f"{settings.DATE_DISPLAY_FORMAT} %H:%M:%S") \
        .replace(tzinfo=tz).isoformat()


def internal_reference(txn: Transaction) -> str:
    return settings.INTERNAL_REFERENCE_TEMPLATE.format(
        source_key=txn.source_key, external_id=txn.external_id, fingerprint=txn.fingerprint,
        batch_id=txn.batch_id,
        external_id_or_fingerprint=txn.external_id or
        txn.fingerprint[: settings.INTERNAL_REFERENCE_FINGERPRINT_CHARS])


def _ref_id(meta_item: dict | None, kind: str, name: str) -> str:
    if not meta_item:
        raise PayloadError(f"Unknown {kind} '{name}' (not found in Firefly).")
    return meta_item["id"]


def build_group_payload(txn: Transaction, meta: Metadata, *, apply_rules: bool = False) -> dict:
    if txn.txn_type not in settings.FIREFLY_TYPE_MAP:
        raise PayloadError(f"Unsupported transaction type '{txn.txn_type}'.")
    if txn.amount is None or txn.amount == 0:
        raise PayloadError("Amount is missing or zero.")
    if not txn.date:
        raise PayloadError("Date is missing.")
    if not meta.account_by_id(txn.account_id):
        raise PayloadError("Source account is missing or unknown.")

    entries_in = split_processing.entries_for(txn)
    if txn.splits and not split_processing.is_balanced(txn):
        raise PayloadError("Split lines do not add up to the transaction amount.")

    reimb_tags = [settings.REIMBURSEMENT_TAG] if txn.reimbursement else []
    entries = []
    for e in entries_in:
        out: dict = {
            "type": settings.FIREFLY_TYPE_MAP[txn.txn_type],
            "date": _iso(txn.date, txn.time),
            "amount": str(quantize_money(e["amount"])),
            "description": e["description"][: settings.FIREFLY_DESCRIPTION_MAX_LENGTH],
            "currency_code": txn.currency,
        }
        if txn.txn_type == "expense":
            out["source_id"] = txn.account_id
            if txn.counterparty:
                out["destination_name"] = txn.counterparty
        elif txn.txn_type == "income":
            out["destination_id"] = txn.account_id
            if txn.counterparty:
                out["source_name"] = txn.counterparty
        else:
            src, dst = txn.transfer_endpoints()
            if not meta.account_by_id(src) or not meta.account_by_id(dst) or src == dst:
                raise PayloadError("Transfer needs two different, known accounts.")
            out["source_id"], out["destination_id"] = src, dst
        if e["category"] and txn.txn_type != "transfer":
            out["category_id"] = _ref_id(meta.category(e["category"]), "category", e["category"])
        if e["budget"] and txn.txn_type == "expense":
            out["budget_id"] = _ref_id(meta.budget(e["budget"]), "budget", e["budget"])
        if e["bill"] and txn.txn_type == "expense":
            out["bill_id"] = _ref_id(meta.bill(e["bill"]), "bill", e["bill"])
        tags = list(dict.fromkeys([*e["tags"], *reimb_tags]))
        if tags:
            out["tags"] = tags
        notes = e["notes"]
        if txn.reimbursement and settings.REIMBURSEMENT_NOTE:
            notes = (notes + "\n" if notes else "") + settings.REIMBURSEMENT_NOTE
        if notes:
            out["notes"] = notes[: settings.FIREFLY_NOTES_MAX_LENGTH]
        if settings.SEND_EXTERNAL_ID and txn.external_id:
            out["external_id"] = txn.external_id
        out["internal_reference"] = internal_reference(txn)
        if settings.POSTED_DATE_FIELD and txn.posted_date:
            out[settings.POSTED_DATE_FIELD] = _iso(txn.posted_date, "")
        entries.append(out)

    group: dict = {"error_if_duplicate_hash": settings.ERROR_IF_DUPLICATE_HASH,
                   "apply_rules": bool(apply_rules), "fire_webhooks": settings.FIRE_WEBHOOKS,
                   "transactions": entries}
    if len(entries) > 1:
        group["group_title"] = settings.GROUP_TITLE_TEMPLATE.format(description=txn.description)[:255]
    return group
