"""Maintenance for the local import-history table."""
from __future__ import annotations

import json

from firefly.api import FireflyAPIError, FireflyError
from services.batch_service import delete_batch_data

# A full history clear also forgets completed imports. In-progress/failed batches
# are kept so they can be resumed; they have their own Delete button instead.
_CLEARABLE_BATCH_STATES = ("uploaded", "cancelled")


class HistoryService:
    def __init__(self, repo, client_factory):
        self.repo, self.client_factory = repo, client_factory

    def summary(self) -> dict:
        rows = self.repo.list_import_history()
        sources: dict[str, int] = {}
        for r in rows:
            sources[r["source_key"]] = sources.get(r["source_key"], 0) + 1
        return {
            "total": len(rows),
            "active": sum(1 for r in rows if r["active"]),
            "stale": sum(1 for r in rows if not r["active"]),
            "sources": sources,
        }

    def clear(self, *, source_key: str = "", batch_id: str = "") -> dict:
        removed = self.repo.clear_import_history(source_key=source_key, batch_id=batch_id)
        batches = 0
        if not source_key:
            if batch_id:
                candidates = [self.repo.get_batch(batch_id)]
            else:
                candidates = self.repo.list_batches(limit=1_000_000)
            for b in candidates:
                if b and b["state"] in _CLEARABLE_BATCH_STATES:
                    delete_batch_data(self.repo, b["id"])
                    batches += 1
        return {"removed": removed, "batches": batches, "summary": self.summary()}

    def sync(self) -> dict:
        """Check remembered groups against Firefly, including rows already marked missing.

        The upload journal is also consulted, so sync still works after a local
        history clear and can recreate duplicate memory for groups Firefly has.
        """
        client = self.client_factory()
        rows = self.repo.list_import_history()
        groups = self.repo.list_upload_history_groups()
        candidates: dict[str, dict] = {}
        skipped = 0
        for row in rows:
            gid = row.get("firefly_group_id")
            if not gid:
                skipped += 1
                continue
            candidates.setdefault(gid, {"rows": [], "txn": None, "batch_id": "", "txn_id": ""})["rows"].append(row)
        for group in groups:
            gid = group.get("firefly_group_id")
            if not gid:
                continue
            try:
                txn = json.loads(group.get("data") or "{}")
            except (TypeError, ValueError):
                txn = {}
            candidate = candidates.setdefault(gid, {"rows": [], "txn": None,
                                                    "batch_id": "", "txn_id": ""})
            candidate.update(txn=txn, batch_id=group["batch_id"], txn_id=group["txn_id"])

        checked = present = missing = errors = 0
        for gid, candidate in candidates.items():
            checked += 1
            try:
                client.get(f"transactions/{gid}")
            except FireflyAPIError as e:
                if e.status == 404:
                    self.repo.mark_history_group_checked(gid, missing=True)
                    missing += 1
                else:
                    errors += 1
                continue
            except FireflyError:
                errors += 1
                continue
            self.repo.mark_history_group_checked(gid, missing=False)
            if not candidate["rows"] and candidate["txn"]:
                txn = candidate["txn"]
                self.repo.ensure_history(txn.get("source_key", ""), txn.get("external_id", ""),
                                         txn.get("fingerprint", ""), candidate["batch_id"],
                                         candidate["txn_id"], gid)
            present += 1
        return {"checked": checked, "present": present, "missing": missing,
                "errors": errors, "skipped": skipped, "summary": self.summary()}
