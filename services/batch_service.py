"""
Orchestration used by the web layer: create batches, add files, prepare (parse +
suggest + validate), apply edits, and complete review. The web layer never talks to
readers or SQL directly.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import uuid
from datetime import date
from pathlib import Path

import settings
from firefly.api import FireflyAPIError, FireflyUnavailable
from firefly.metadata import MetadataStore
from processing import duplicates, source_registry, split_processing, validation
from processing.csv_readers import SourceFormatError
from processing.models import Transaction
from processing.normalization import (NormalizationError, file_sha256, is_valid_iso_date,
                                      money_str, parse_money)
from processing.transaction_builder import build_transactions
from storage.repository import Repository

log = logging.getLogger(__name__)


class ServiceError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def safe_stored_name(original: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original).name).strip("._") or "file"
    return stem[: settings.STORED_FILENAME_MAX_LENGTH]


def delete_batch_data(repo: Repository, bid: str) -> bool:
    """Remove a batch's files from disk and its rows from SQLite."""
    for f in repo.list_files(bid):
        Path(f["stored_path"]).unlink(missing_ok=True)
    shutil.rmtree(settings.PENDING_BATCHES_DIR / bid, ignore_errors=True)
    return repo.delete_batch(bid)


# Editor fields the browser may change, and how to coerce them. `id` and `batch_id`
# are deliberately excluded: they are keys used by the review URL and upload journal.
_TEXT_FIELDS = {"description", "counterparty", "category", "budget", "bill", "notes", "currency",
                "external_id", "merchant", "source_category", "source_subcategory", "source_type",
                "source_key", "filename", "imported_at", "fingerprint"}
_BOOL_FIELDS = {"reimbursement", "reviewed", "excluded", "flip_direction", "generated"}
_ID_FIELDS = {"account_id", "other_account_id"}
_DATE_FIELDS = {"date", "posted_date"}
_INT_FIELDS = {"row_number", "seq"}
_JSON_OBJECT_FIELDS = {"hints", "suggestions", "normalized", "field_origin"}
_JSON_LIST_FIELDS = {"flags"}
_SOURCE_PREFIXES = ("source_row.", "source_extra.")


def _json_field(value, expected, name: str):
    """Parse an edited JSON field without letting the browser corrupt its shape."""
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        raise ServiceError(f"{name} must be valid JSON.")
    if not isinstance(parsed, expected):
        kind = "object" if expected is dict else "list"
        raise ServiceError(f"{name} must be a JSON {kind}.")
    return parsed


class BatchService:
    def __init__(self, repo: Repository, metadata: MetadataStore):
        self.repo, self.metadata = repo, metadata

    # ── batches / files ────────────────────────────────────────────────────
    def create_batch(self) -> str:
        label = settings.BATCH_LABEL_TEMPLATE.format(date=date.today().strftime(settings.BATCH_LABEL_DATE_FORMAT))
        return self.repo.create_batch(label)

    def require_batch(self, bid: str) -> dict:
        b = self.repo.get_batch(bid)
        if not b:
            raise ServiceError("Batch not found.", 404)
        return b

    def add_file(self, bid: str, original_name: str, data: bytes) -> dict:
        b = self.require_batch(bid)
        if b["state"] not in ("created", "files_selected"):
            raise ServiceError("Files can only be added before the batch is prepared. Start a new batch.", 409)
        if Path(original_name).suffix.lower() not in settings.ALLOWED_UPLOAD_EXTENSIONS:
            raise ServiceError(f"Unsupported file type. Allowed: {', '.join(settings.ALLOWED_UPLOAD_EXTENSIONS)}")
        if not data:
            raise ServiceError("The file is empty.")
        folder = settings.PENDING_BATCHES_DIR / bid
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid.uuid4().hex[:8]}_{safe_stored_name(original_name)}"
        path.write_bytes(data)
        sha = file_sha256(path)
        if any(f["sha256"] == sha for f in self.repo.list_files(bid)):
            path.unlink(missing_ok=True)
            raise ServiceError("That exact file is already in this batch.")
        fid = self.repo.add_file(bid, Path(original_name).name, str(path), sha, len(data))
        if b["state"] == "created":
            self.repo.set_state(bid, "files_selected")
        seen_before = (not b["settings"].get("ignore_import_history")
                       and self.repo.file_hash_seen_in_uploaded_batch(sha))
        return {"id": fid, "warnings": (["This exact file was already imported in an earlier batch "
                                         "(local history only; Firefly was not checked)."]
                if seen_before else [])}

    def remove_file(self, bid: str, fid: str) -> None:
        self._require_editable_files(bid)
        f = self.repo.get_file(fid)
        if f and f["batch_id"] == bid:
            Path(f["stored_path"]).unlink(missing_ok=True)
            self.repo.remove_file(fid)

    def delete_batch(self, bid: str) -> None:
        self.require_batch(bid)
        delete_batch_data(self.repo, bid)

    def set_file_source(self, bid: str, fid: str, source_key: str) -> None:
        self._require_editable_files(bid)
        f = self.repo.get_file(fid)
        if not f or f["batch_id"] != bid:
            raise ServiceError("File not found.", 404)
        if source_key:
            enabled = {s["key"] for s in source_registry.list_sources()}
            if source_key not in enabled:
                raise ServiceError("Unknown or disabled import source.")
            cfg = settings.SOURCES[source_key]
            from processing.csv_readers import read_table
            try:
                read_table(Path(f["stored_path"]), cfg["required_columns"], cfg.get("delimiter", ","))
            except SourceFormatError as e:
                raise ServiceError(str(e))
        self.repo.set_file_source(fid, source_key or None)

    def list_files(self, bid: str) -> list[dict]:
        out = []
        for f in self.repo.list_files(bid):
            try:
                detected = source_registry.detect_sources(Path(f["stored_path"]))
            except SourceFormatError:
                detected = []
            out.append({"id": f["id"], "name": f["original_name"], "size": f["size_bytes"],
                        "source_key": f["source_key"], "detected_sources": detected})
        return out

    def _require_editable_files(self, bid: str) -> None:
        if self.require_batch(bid)["state"] not in ("created", "files_selected"):
            raise ServiceError("Files can no longer be changed for this batch.", 409)

    # ── prepare ────────────────────────────────────────────────────────────
    def prepare(self, bid: str) -> dict:
        b = self.require_batch(bid)
        if b["state"] != "files_selected":
            raise ServiceError("This batch has already been prepared.", 409)
        files = self.repo.list_files(bid)
        if not files:
            raise ServiceError("Add at least one file.")
        if any(not f["source_key"] for f in files):
            raise ServiceError("Choose an import source for every file.")
        meta = self.metadata.get(refresh=True)
        results, problems = [], []
        for f in files:
            try:
                res = source_registry.get_reader(f["source_key"]).read(Path(f["stored_path"]), f["original_name"])
                results.append(res)
                self.repo.set_file_row_count(f["id"], res.row_count)
            except SourceFormatError as e:
                problems.append({"file": f["original_name"], "error": str(e)})
                if settings.MOVE_REJECTED_FILES:
                    self._move(f, settings.REJECTED_DIR, bid)
        if problems:
            raise ServiceError("; ".join(f"{p['file']}: {p['error']}" for p in problems))
        txns = build_transactions(bid, results, meta, self.repo,
                                  ignore_history=bool(b["settings"].get("ignore_import_history")),
                                  dismissed_history_ids=b["settings"].get("dismissed_history_ids", []))
        self.repo.replace_transactions(bid, [t.to_dict() for t in txns])
        notes = self._batch_notes(results)
        self.repo.update_batch_settings(bid, prepare_notes=notes)
        self.repo.set_state(bid, "parsed")
        self.repo.set_state(bid, "reviewing")
        log.info("Prepared batch %s: %d transactions", bid, len(txns))
        return {"count": len(txns), "notes": notes}

    @staticmethod
    def _batch_notes(results) -> list[str]:
        notes = []
        for r in results:
            notes += [f"{r.filename}: {n}" for n in r.notes]
            notes += [f"{r.filename}: row {s['row_number']} skipped — {s['reason']}" for s in r.skipped]
        by_source: dict[str, list] = {}
        for r in results:
            dates = [t.date for t in r.transactions if t.date]
            if dates:
                by_source.setdefault(r.source_key, []).append((r.filename, min(dates), max(dates)))
        for key, spans in by_source.items():
            for i, a in enumerate(spans):
                for b in spans[i + 1:]:
                    if a[1] <= b[2] and b[1] <= a[2]:
                        notes.append(f"Date ranges overlap for source {key}: {a[0]} and {b[0]}.")
        return notes

    def _move(self, f: dict, dest: Path, bid: str) -> None:
        src = Path(f["stored_path"])
        if not src.exists():
            return
        dest.mkdir(parents=True, exist_ok=True)
        target = dest / f"{bid}_{src.name}"
        shutil.move(str(src), str(target))
        self.repo.update_file_path(f["id"], str(target))

    def archive_files(self, bid: str) -> None:
        if settings.MOVE_PROCESSED_FILES:
            for f in self.repo.list_files(bid):
                self._move(f, settings.PROCESSED_DIR, bid)

    # ── reading ────────────────────────────────────────────────────────────
    def load(self, bid: str) -> list[Transaction]:
        return [Transaction.from_dict(d) for d in self.repo.list_transactions(bid)]

    def refresh_history_flags(self, bid: str) -> int:
        """Re-evaluate only local-history warnings after settings/history changes."""
        b = self.require_batch(bid)
        txns = self.load(bid)
        for t in txns:
            t.flags = [f for f in t.flags if f.get("code") != "duplicate_history"]
        duplicates.flag_history(txns, self.repo,
                                ignore=bool(b["settings"].get("ignore_import_history")),
                                dismissed_ids=b["settings"].get("dismissed_history_ids", []))
        self.repo.replace_transactions(bid, [t.to_dict() for t in txns])
        return sum(1 for t in txns for f in t.flags if f.get("code") == "duplicate_history")

    def locked_ids(self, bid: str) -> set[str]:
        return {g["txn_id"] for g in self.repo.get_groups(bid) if g["status"] in settings.UPLOAD_LOCKED_STATUSES}

    def public_transaction(self, t: Transaction, meta, locked: set[str]) -> dict:
        d = t.to_dict()
        acct = meta.account_by_id(t.account_id)
        d["account"] = acct["name"] if acct else ""
        other = meta.account_by_id(t.other_account_id)
        d["other_account"] = other["name"] if other else ""
        d["amount_display"] = money_str(t.amount)
        d["split_summary"] = split_processing.split_summary(t) if t.splits else None
        d["locked"] = t.id in locked
        d["levels"] = validation.count_levels(t)
        d["messages_all"] = [] if t.excluded else t.all_messages
        d["duplicate"] = any(m["code"].startswith("duplicate") for m in t.all_messages) and not t.excluded
        d["transfer_match"] = any(m["code"] == "transfer_match" for m in t.all_messages)
        if t.txn_type == "transfer" and t.amount:
            s, e = t.transfer_endpoints()
            d["transfer_from"] = (meta.account_by_id(s) or {}).get("name", "")
            d["transfer_to"] = (meta.account_by_id(e) or {}).get("name", "")
        return d

    # ── editing ────────────────────────────────────────────────────────────
    def edit_transaction(self, bid: str, tid: str, changes: dict, *,
                         allow_new_categories: bool = False, allow_new_tags: bool = False) -> Transaction:
        b = self.require_batch(bid)
        if b["state"] not in settings.EDITABLE_BATCH_STATES:
            raise ServiceError("This batch can no longer be edited.", 409)
        if tid in self.locked_ids(bid):
            raise ServiceError("This transaction was already submitted to Firefly and is locked.", 409)
        raw = self.repo.get_transaction(bid, tid)
        if not raw:
            raise ServiceError("Transaction not found.", 404)
        t = Transaction.from_dict(raw)
        # Creating on demand keeps Firefly's own IDs in the cache, so validation and
        # the final payload can still resolve a category the user just typed.
        make_category = allow_new_categories or settings.ALLOW_NEW_CATEGORIES
        make_tag = allow_new_tags or settings.ALLOW_NEW_TAGS
        if make_category and "category" in changes:
            name = str(changes["category"] or "").strip()
            if name:
                self._ensure_ref("category", name)
        if make_tag and "tags" in changes:
            for tag in changes["tags"] or []:
                name = str(tag or "").strip()
                if name:
                    self._ensure_ref("tag", name)
        if "splits" in changes:
            # Split lines use the same category/tag values as the main editor, so
            # "Allow new" has to create those values too.
            for split in split_processing.clean_splits(changes["splits"]):
                if make_category and split["category"]:
                    self._ensure_ref("category", split["category"])
                if make_tag:
                    for tag in split["tags"]:
                        self._ensure_ref("tag", tag)
        meta = self.metadata.get()
        for name, value in changes.items():
            self._apply_one(t, name, value)
            if name != "reviewed":
                t.flags = [f for f in t.flags if f.get("clears_on") != name]
        t.messages = validation.validate_transaction(t, meta)
        self.repo.save_transaction(bid, t.to_dict())
        if b["state"] in ("review_complete", "validated"):
            self.repo.set_state(bid, "reviewing")
        return t

    def _ensure_ref(self, kind: str, name: str) -> None:
        name = " ".join(str(name or "").split())   # same normalization as _TEXT_FIELDS
        if not name:
            return
        try:
            if kind == "category":
                self.metadata.ensure_category(name)
            else:
                self.metadata.ensure_tag(name)
        except (FireflyAPIError, FireflyUnavailable, ValueError) as e:
            raise ServiceError(f"Could not create {kind} '{name}' in Firefly: {e}", 502) from e

    def _apply_one(self, t: Transaction, name: str, value) -> None:
        if name in _TEXT_FIELDS:
            setattr(t, name, " ".join(str(value or "").split()) if name != "notes" else str(value or "").strip())
        elif name in _BOOL_FIELDS:
            setattr(t, name, bool(value))
        elif name in _ID_FIELDS:
            setattr(t, name, str(value or ""))
        elif name in _DATE_FIELDS:
            v = str(value or "").strip()
            if v and not is_valid_iso_date(v):
                raise ServiceError(f"Invalid date for {name}: use YYYY-MM-DD.")
            setattr(t, name, v)
        elif name in _INT_FIELDS:
            try:
                setattr(t, name, int(str(value)))
            except (TypeError, ValueError):
                raise ServiceError(f"Invalid integer for {name}.")
        elif name.startswith(_SOURCE_PREFIXES):
            bag, key = name.split(".", 1)
            current = dict(getattr(t, bag) or {})
            current[key] = str(value or "")
            setattr(t, bag, current)
        elif name == "time":
            v = str(value or "").strip()
            if v and not re.fullmatch(r"\d{2}:\d{2}:\d{2}", v):
                raise ServiceError("Invalid time: use HH:MM:SS.")
            t.time = v
        elif name == "amount":
            try:
                t.amount = parse_money(str(value))
            except NormalizationError as e:
                raise ServiceError(str(e))
        elif name == "txn_type":
            if value not in settings.TRANSACTION_TYPES:
                raise ServiceError("Unknown transaction type.")
            t.txn_type = value
            if value != "transfer":
                t.other_account_id, t.flip_direction = "", False
            if value != "expense":
                t.budget, t.bill = "", ""
            if value == "transfer":
                t.category, t.counterparty = "", ""
        elif name == "tags":
            t.tags = list(dict.fromkeys(str(x).strip() for x in (value or []) if str(x).strip()))
        elif name == "splits":
            t.splits = split_processing.clean_splits(value)
        elif name in _JSON_OBJECT_FIELDS:
            setattr(t, name, _json_field(value, dict, name))
        elif name in _JSON_LIST_FIELDS:
            setattr(t, name, _json_field(value, list, name))
        else:
            raise ServiceError(f"Field '{name}' cannot be edited.")
        if name not in ("reviewed", "excluded"):
            t.mark_origin(name, "user")

    # ── progress / completion ──────────────────────────────────────────────
    @staticmethod
    def progress(txns: list[Transaction]) -> dict:
        live = [t for t in txns if not t.excluded]
        lv = [validation.count_levels(t) for t in live]
        return {"total": len(txns), "included": len(live),
                "reviewed": sum(1 for t in live if t.reviewed),
                "needs_review": sum(1 for t in live if not t.reviewed),
                "warnings": sum(1 for c in lv if c["warning"]),
                "errors": sum(1 for c in lv if c["error"]), "excluded": len(txns) - len(live)}

    def complete_review(self, bid: str) -> None:
        b = self.require_batch(bid)
        if b["state"] == "reviewing":
            self.repo.set_state(bid, "review_complete")
        elif b["state"] not in ("review_complete", "validated", "partially_uploaded", "failed"):
            raise ServiceError("Batch is not in review.", 409)

    def to_validated(self, bid: str, refresh_meta: bool = False) -> list[Transaction]:
        """Entering the finalize page: review_complete -> validated, with a full re-validation."""
        b = self.require_batch(bid)
        if b["state"] == "reviewing":
            self.repo.set_state(bid, "review_complete")
            b["state"] = "review_complete"
        txns = self.revalidate_all(bid, refresh_meta=refresh_meta)
        if b["state"] in ("review_complete", "validated", "approved"):
            self.repo.set_state(bid, "validated")
        elif b["state"] not in ("partially_uploaded", "failed"):
            raise ServiceError("Batch is not ready to finalize.", 409)
        return txns

    def revalidate_all(self, bid: str, refresh_meta: bool = False) -> list[Transaction]:
        meta = self.metadata.get(refresh=refresh_meta)
        txns = self.load(bid)
        locked = self.locked_ids(bid)
        validation.revalidate([t for t in txns if t.id not in locked], meta)
        self.repo.save_transactions(bid, [t.to_dict() for t in txns])
        return txns
