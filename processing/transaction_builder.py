"""Turn reader output into reviewable Transactions (accounts, suggestions, flags)."""
from __future__ import annotations

from datetime import datetime, timezone

import settings
from firefly.accounts import resolve_source_account
from firefly.metadata import Metadata
from processing import categorization, duplicates, validation
from processing.models import Transaction
from processing.source_readers.base import ReadResult
from storage.repository import Repository

_SOURCE_FIELDS = ("date", "posted_date", "amount", "description", "merchant", "external_id")


def build_transactions(batch_id: str, results: list[ReadResult], meta: Metadata,
                       repo: Repository, *, ignore_history: bool = False,
                       dismissed_history_ids=()) -> list[Transaction]:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    account_for: dict[str, str] = {}
    for r in results:
        if r.source_key not in account_for:
            account_for[r.source_key], _ = resolve_source_account(settings.SOURCES[r.source_key], meta)

    txns: list[Transaction] = []
    for r in results:
        duplicates.assign_fingerprints(r.transactions)
        txns.extend(r.transactions)

    for seq, t in enumerate(txns, start=1):
        t.seq, t.batch_id, t.id, t.imported_at = seq, batch_id, f"{batch_id}-{seq:05d}", now
        t.account_id = account_for.get(t.source_key, "")
        if not t.account_id:
            cfg = settings.SOURCES[t.source_key]
            t.add_flag("warning", "account_unmapped",
                       f"No Firefly account matched '{cfg.get('firefly_account_name')}'. Pick the account here, or "
                       "set firefly_account_name / firefly_account_id for this source in settings.py.",
                       field="account_id", clears_on="account_id")
        for f in _SOURCE_FIELDS:
            if getattr(t, f):
                t.mark_origin(f, "source")
        t.mark_origin("account_id", "source")
        categorization.apply_suggestions(t, meta)
        if (settings.AUTO_EXCLUDE_BEFORE_TRACKING_START and t.date
                and t.date < settings.TRACKING_START_DATE.isoformat()):
            t.excluded = True
            t.add_flag("info", "auto_excluded",
                       f"Excluded automatically: dated before the tracking start "
                       f"({settings.TRACKING_START_DATE}). Untick Exclude to import it anyway.",
                       field="excluded", clears_on="excluded")

    duplicates.flag_duplicates(txns, repo, ignore_history=ignore_history,
                               dismissed_history_ids=dismissed_history_ids)
    duplicates.flag_transfer_matches(txns)
    if settings.TRANSFER_CROSS_FILE_AUTO_APPLY:
        for t in txns:
            other_src = t.hints.get("transfer_match_source")
            if other_src and t.txn_type != "transfer" and account_for.get(other_src):
                t.txn_type, t.other_account_id = "transfer", account_for[other_src]
                t.mark_origin("txn_type", "suggested")
                t.mark_origin("other_account_id", "suggested")
    validation.revalidate(txns, meta)
    return txns
