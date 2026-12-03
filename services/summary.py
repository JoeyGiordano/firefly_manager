"""Finalize-page numbers and the upload gate (what blocks / what needs a decision)."""
from __future__ import annotations

from decimal import Decimal

import settings
from processing import source_registry
from processing.models import Transaction
from processing.normalization import money_str


def build_summary(txns: list[Transaction], files: list[dict]) -> dict:
    live = [t for t in txns if not t.excluded]
    dates = sorted(t.date for t in live if t.date)
    totals = {k: Decimal(0) for k in settings.TRANSACTION_TYPES}
    counts = {k: 0 for k in settings.TRANSACTION_TYPES}
    for t in live:
        if t.txn_type in totals and t.amount is not None:
            totals[t.txn_type] += abs(t.amount)
            counts[t.txn_type] += 1
    # Local-history duplicates get their own count/decision so they are not hidden
    # inside the generic warning bucket.
    lv = [{level: sum(1 for m in t.all_messages
                      if m["level"] == level and m.get("code") != "duplicate_history")
           for level in settings.MESSAGE_LEVELS} for t in live]
    labels = {s["key"]: s["label"] for s in source_registry.list_sources(enabled_only=False)}
    return {
        "files": [{"name": f["original_name"], "source": labels.get(f["source_key"], f["source_key"]),
                   "rows": f["row_count"]} for f in files],
        "date_range": [dates[0], dates[-1]] if dates else [],
        "transactions": len(live), "excluded": len(txns) - len(live),
        "totals": {k: money_str(v) for k, v in totals.items()}, "counts": counts,
        "split_groups": sum(1 for t in live if t.splits),
        "entries": sum(max(1, len(t.splits)) for t in live),
        "reimbursements": sum(1 for t in live if t.reimbursement),
        "unreviewed": sum(1 for t in live if not t.reviewed),
        "duplicates": sum(1 for t in live if any(m["code"].startswith("duplicate") for m in t.all_messages)),
        "history_duplicates": sum(1 for t in live
                                  if any(m.get("code") == "duplicate_history" for m in t.all_messages)),
        "warnings": sum(c["warning"] for c in lv),
        "errors": sum(c["error"] for c in lv),
    }


def evaluate_gate(summary: dict, batch_settings: dict, *, firefly_ok: bool, batch_state: str,
                  already_uploaded: bool = False) -> dict:
    """Return {'can_upload': bool, 'blocking': [...], 'needs_decision': [...]}."""
    blocking, decisions = [], []
    if already_uploaded or batch_state == "uploaded":
        blocking.append("This batch has already been submitted.")
    if not firefly_ok:
        blocking.append("Firefly is unavailable or the API token is invalid.")
    if summary["errors"]:
        blocking.append(f"{summary['errors']} blocking error(s) must be fixed or the rows excluded.")
    if summary["transactions"] == 0:
        blocking.append("There is nothing to upload.")
    if summary["warnings"] and not batch_settings.get("allow_warnings"):
        decisions.append(f"{summary['warnings']} warning(s): tick 'Allow transactions with warnings' to proceed.")
    if summary.get("history_duplicates") and not batch_settings.get("allow_warnings"):
        decisions.append(f"{summary['history_duplicates']} local-history duplicate warning(s): dismiss them "
                         "individually, ignore local history for this batch, or allow warnings to proceed.")
    if summary["unreviewed"] and not batch_settings.get("include_unreviewed"):
        decisions.append(f"{summary['unreviewed']} unreviewed: tick 'Include unreviewed transactions' to proceed.")
    return {"can_upload": not blocking and not decisions, "blocking": blocking, "needs_decision": decisions}
