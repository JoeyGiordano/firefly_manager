"""Fingerprints, duplicate detection and cross-file transfer matching."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime

import settings
from processing.models import Transaction
from processing.normalization import make_fingerprint, money_str
from storage.repository import Repository


def assign_fingerprints(txns: list[Transaction]) -> None:
    """Identical rows in one file get an occurrence counter, so a real repeat purchase is
    not mistaken for a duplicate, and re-importing the same file reproduces the same values."""
    seen: Counter = Counter()
    for t in txns:
        vals = {"source_key": t.source_key, "date": t.date, "posted_date": t.posted_date,
                "amount": money_str(t.amount), "description": t.description}
        base = make_fingerprint(vals, 0)
        t.fingerprint = make_fingerprint(vals, seen[(t.filename, base)])
        seen[(t.filename, base)] += 1


def flag_duplicates(txns: list[Transaction], repo: Repository) -> None:
    ext_seen: defaultdict = defaultdict(list)
    for t in txns:
        if t.external_id:
            ext_seen[(t.source_key, t.external_id)].append(t)
    for group in ext_seen.values():
        if len(group) > 1:
            for t in group:
                t.add_flag("error", "duplicate_in_batch",
                           f"Another row in this batch has the same source ID '{t.external_id}'. "
                           "Exclude one of them.", field="external_id")
    for t in txns:
        hit = repo.find_history(t.source_key, t.external_id, t.fingerprint)
        if hit:
            how = "same source ID" if hit["matched_on"] == "external_id" else "same date/amount/description"
            t.add_flag("warning", "duplicate_history",
                       f"Possibly already imported ({how}; batch {hit['batch_id']}, {hit['imported_at'][:10]}).")


def flag_transfer_matches(txns: list[Transaction]) -> None:
    """Opposite amounts on nearby dates in DIFFERENT sources => possible transfer."""
    if not settings.TRANSFER_MATCH_ENABLED:
        return
    live = [t for t in txns if t.amount and t.date]
    for i, a in enumerate(live):
        for b in live[i + 1:]:
            if a.source_key == b.source_key or a.amount != -b.amount:
                continue
            gap = abs((datetime.strptime(a.date, settings.DATE_DISPLAY_FORMAT) -
                       datetime.strptime(b.date, settings.DATE_DISPLAY_FORMAT)).days)
            if gap > settings.TRANSFER_MATCH_DAY_TOLERANCE:
                continue
            for x, y in ((a, b), (b, a)):
                x.add_flag("warning", "transfer_match",
                           f"Possible transfer with a row from {y.source_key} on {y.date} "
                           f"({money_str(y.amount)}). Confirm or change the type to Transfer.",
                           field="txn_type", clears_on="txn_type")
                x.hints.setdefault("transfer_match_source", y.source_key)
