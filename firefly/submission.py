"""
Journaled submission.

Order of operations (spec §10.7):
  approve()  -> snapshot every payload into SQLite (status 'pending')  [no API write]
  run()      -> for each pending/failed/uncertain group: mark 'sending', POST, record result
A group in 'submitted' or 'duplicate_rejected' is NEVER sent again. If a request may have
reached Firefly but we never saw the answer, the group becomes 'uncertain' and is only
re-sent with Firefly's duplicate-hash protection forced on.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from decimal import Decimal

import settings
from firefly.api import (FireflyAPIError, FireflyAuthError, FireflyClient, FireflyConfigError,
                         FireflyError, FireflyUnavailable)
from firefly.metadata import MetadataStore
from firefly.transactions import PayloadError, build_group_payload
from processing import validation
from services import summary as summary_mod
from services.batch_service import BatchService, ServiceError
from storage.repository import Repository

log = logging.getLogger(__name__)


class Submitter:
    def __init__(self, repo: Repository, service: BatchService, metadata: MetadataStore, client_factory):
        self.repo, self.service, self.metadata, self.client_factory = repo, service, metadata, client_factory

    # ── approval: build the journal, nothing is sent ───────────────────────
    def approve(self, bid: str) -> dict:
        b = self.service.require_batch(bid)
        if b["state"] == "uploaded":
            raise ServiceError("This batch has already been submitted.", 409)
        if b["state"] not in ("validated", "partially_uploaded", "failed"):
            raise ServiceError("Finish the review and open the finalize page first.", 409)
        meta = self.metadata.get(refresh=settings.REQUIRE_FRESH_METADATA_FOR_UPLOAD)
        txns = self.service.revalidate_all(bid, refresh_meta=False)
        files = self.repo.list_files(bid)
        summ = summary_mod.build_summary(txns, files)
        gate = summary_mod.evaluate_gate(summ, b["settings"], firefly_ok=True, batch_state=b["state"])
        if not gate["can_upload"]:
            raise ServiceError(" ".join(gate["blocking"] + gate["needs_decision"]), 409)

        # Default batch ID = exact local time the upload was approved. Once stamped,
        # retries keep that same ID; a typed label is kept instead.
        if not b["settings"].get("label_overridden"):
            label = datetime.now().strftime(settings.BATCH_LABEL_UPLOAD_FORMAT)
            self.repo.set_label(bid, label)
            self.repo.update_batch_settings(bid, label=label, label_overridden=True)
            b["label"] = label
            b["settings"] = {**b["settings"], "label": label, "label_overridden": True}

        include_unrev = b["settings"].get("include_unreviewed")
        wanted = [t for t in txns if not t.excluded and (t.reviewed or include_unrev)]
        wanted_ids = {t.id for t in wanted}
        for t in wanted:
            existing = self.repo.get_group(bid, t.id)
            if existing and existing["status"] in settings.UPLOAD_DONE_STATUSES:
                continue
            try:
                payload = build_group_payload(t, meta, apply_rules=b["settings"].get("apply_rules", False))
            except PayloadError as e:
                raise ServiceError(f"Transaction {t.id}: {e}", 409)
            keep = "uncertain" if existing and existing["status"] == "uncertain" else "pending"
            self.repo.upsert_group(bid, t.id, payload, keep)
        for g in self.repo.get_groups(bid):
            if g["txn_id"] not in wanted_ids and g["status"] not in settings.UPLOAD_DONE_STATUSES:
                self.repo.update_group(bid, g["txn_id"], status="cancelled")
        self.repo.set_state(bid, "approved")
        groups = [g for g in self.repo.get_groups(bid) if g["status"] in settings.UPLOAD_RETRYABLE_STATUSES]
        return {"groups": len(groups),
                "entries": sum(len(json.loads(g["payload_json"])["transactions"]) for g in groups)}

    # ── submission ─────────────────────────────────────────────────────────
    def run(self, bid: str) -> dict:
        b = self.service.require_batch(bid)
        if b["state"] != "approved":
            raise ServiceError("Batch must be approved before upload.", 409)
        try:
            client: FireflyClient = self.client_factory()
        except FireflyConfigError as e:
            raise ServiceError(str(e), 503)
        self.repo.set_state(bid, "uploading")
        aborted = None
        for g in self.repo.get_groups(bid):
            if g["status"] not in settings.UPLOAD_RETRYABLE_STATUSES:
                continue
            aborted = self._send_one(client, bid, g)
            if aborted:
                break
        self.verify(bid, client)
        return self._finish(bid, aborted)

    def _send_one(self, client: FireflyClient, bid: str, g: dict) -> str | None:
        tid, was_uncertain = g["txn_id"], g["status"] == "uncertain"
        payload = json.loads(g["payload_json"])
        if was_uncertain:
            payload["error_if_duplicate_hash"] = True
        self.repo.update_group(bid, tid, status="sending")
        self.repo.increment_attempts(bid, tid)
        try:
            body = client.post("transactions", payload)
        except FireflyAPIError as e:
            if e.is_duplicate and was_uncertain:
                self.repo.update_group(bid, tid, status="duplicate_rejected",
                                       error="Firefly already has this transaction (an earlier interrupted "
                                             "request evidently succeeded).")
            elif e.status in settings.SUBMIT_ABORT_STATUSES:
                self.repo.update_group(bid, tid, status="uncertain", error=str(e))
                return f"Firefly returned HTTP {e.status}."
            else:
                detail = "; ".join(f"{k}: {v}" for k, v in e.errors.items()) if e.errors else ""
                self.repo.update_group(bid, tid, status="failed", error=f"{e.message} {detail}".strip())
            return None
        except FireflyAuthError as e:
            self.repo.update_group(bid, tid, status="uncertain" if was_uncertain else "pending", error=str(e))
            return str(e)
        except FireflyUnavailable as e:
            self.repo.update_group(bid, tid, status="uncertain" if (e.maybe_sent or was_uncertain) else "pending",
                                   error=str(e))
            return str(e)
        gid = str(body.get("data", {}).get("id", ""))
        self.repo.update_group(bid, tid, status="submitted", firefly_group_id=gid, error=None)
        raw = self.repo.get_transaction(bid, tid) or {}
        self.repo.add_history(raw.get("source_key", ""), raw.get("external_id", ""),
                              raw.get("fingerprint", ""), bid, tid, gid)
        return None

    # ── read-back verification ─────────────────────────────────────────────
    def verify(self, bid: str, client: FireflyClient | None = None) -> None:
        if not settings.VERIFY_AFTER_UPLOAD:
            return
        client = client or self.client_factory()
        for g in self.repo.get_groups(bid):
            if g["status"] != "submitted" or g["verified"] is not None or not g["firefly_group_id"]:
                continue
            payload = json.loads(g["payload_json"])
            try:
                got = client.get(f"transactions/{g['firefly_group_id']}")["data"]["attributes"]["transactions"]
            except (FireflyError, KeyError, TypeError) as e:
                self.repo.update_group(bid, g["txn_id"], verify_note=f"Could not read back: {type(e).__name__}")
                continue
            want = payload["transactions"]
            same_count = len(got) == len(want)
            same_sum = sum(Decimal(str(x["amount"])) for x in got) == sum(Decimal(x["amount"]) for x in want)
            same_type = all(a.get("type") == w["type"] for a, w in zip(got, want))
            ok = same_count and same_sum and same_type
            note = "Verified in Firefly." if ok else (
                f"MISMATCH: entries {len(got)}/{len(want)}, sum equal={same_sum}, types equal={same_type}")
            self.repo.update_group(bid, g["txn_id"], verified=1 if ok else 0, verify_note=note)

    def _finish(self, bid: str, aborted: str | None) -> dict:
        groups = self.repo.get_groups(bid)
        active = [g for g in groups if g["status"] != "cancelled"]
        done = [g for g in active if g["status"] in settings.UPLOAD_DONE_STATUSES]
        if active and len(done) == len(active):
            self.repo.set_state(bid, "uploaded")
            self.service.archive_files(bid)
        elif done:
            self.repo.set_state(bid, "partially_uploaded")
        else:
            self.repo.set_state(bid, "failed")
        return {"submitted": len(done), "remaining": len(active) - len(done), "aborted": aborted}

    # ── result view ────────────────────────────────────────────────────────
    def result_rows(self, bid: str) -> list[dict]:
        rows = []
        txns = {t["id"]: t for t in self.repo.list_transactions(bid)}
        for g in self.repo.get_groups(bid):
            t = txns.get(g["txn_id"], {})
            rows.append({"txn_id": g["txn_id"], "status": g["status"], "firefly_group_id": g["firefly_group_id"],
                         "error": g["error"], "attempts": g["attempts"], "verified": g["verified"],
                         "verify_note": g["verify_note"], "description": t.get("description", ""),
                         "date": t.get("date", ""), "amount": t.get("amount", "")})
        return rows
