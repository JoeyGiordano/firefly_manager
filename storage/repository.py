"""All SQLite reads/writes. The rest of the app never writes SQL."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import settings
from storage.db import closing_conn, init_db


class InvalidTransition(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Repository:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or settings.DB_PATH)
        init_db(self.path)

    # ── batches ────────────────────────────────────────────────────────────
    def create_batch(self, label: str = "") -> str:
        bid = uuid.uuid4().hex[:12]
        ts = now_iso()
        with closing_conn(self.path) as c:
            c.execute("INSERT INTO batches(id,state,label,settings_json,created_at,updated_at)"
                      " VALUES (?,?,?,?,?,?)",
                      (bid, "created", label, json.dumps(settings.FINAL_SETTINGS_DEFAULTS), ts, ts))
        return bid

    def get_batch(self, bid: str) -> dict | None:
        with closing_conn(self.path) as c:
            r = c.execute("SELECT * FROM batches WHERE id=?", (bid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["settings"] = json.loads(d.pop("settings_json"))
        return d

    def list_batches(self, limit: int | None = None) -> list[dict]:
        with closing_conn(self.path) as c:
            rows = c.execute("SELECT id,state,label,created_at,updated_at FROM batches "
                             "ORDER BY created_at DESC LIMIT ?",
                             (limit or settings.BATCH_LIST_LIMIT,)).fetchall()
        return [dict(r) for r in rows]

    def set_state(self, bid: str, new_state: str) -> None:
        b = self.get_batch(bid)
        if b is None:
            raise KeyError(bid)
        if new_state not in settings.BATCH_TRANSITIONS.get(b["state"], []):
            raise InvalidTransition(f"Batch cannot move from '{b['state']}' to '{new_state}'.")
        extra = ", approved_at=?" if new_state == "approved" else ""
        args = [new_state, now_iso()] + ([now_iso()] if extra else []) + [bid]
        with closing_conn(self.path) as c:
            c.execute(f"UPDATE batches SET state=?, updated_at=?{extra} WHERE id=?", args)

    def update_batch_settings(self, bid: str, **changes: Any) -> dict:
        b = self.get_batch(bid)
        s = {**b["settings"], **changes}
        with closing_conn(self.path) as c:
            c.execute("UPDATE batches SET settings_json=?, updated_at=? WHERE id=?",
                      (json.dumps(s), now_iso(), bid))
        return s

    def set_label(self, bid: str, label: str) -> None:
        with closing_conn(self.path) as c:
            c.execute("UPDATE batches SET label=?, updated_at=? WHERE id=?", (label, now_iso(), bid))

    # ── files ──────────────────────────────────────────────────────────────
    def add_file(self, bid: str, original_name: str, stored_path: str, sha: str, size: int) -> str:
        fid = uuid.uuid4().hex[:10]
        with closing_conn(self.path) as c:
            c.execute("INSERT INTO files(id,batch_id,original_name,stored_path,sha256,size_bytes,added_at)"
                      " VALUES (?,?,?,?,?,?,?)", (fid, bid, original_name, stored_path, sha, size, now_iso()))
        return fid

    def list_files(self, bid: str) -> list[dict]:
        with closing_conn(self.path) as c:
            rows = c.execute("SELECT * FROM files WHERE batch_id=? ORDER BY added_at, id", (bid,)).fetchall()
        return [dict(r) for r in rows]

    def get_file(self, fid: str) -> dict | None:
        with closing_conn(self.path) as c:
            r = c.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
        return dict(r) if r else None

    def remove_file(self, fid: str) -> None:
        with closing_conn(self.path) as c:
            c.execute("DELETE FROM files WHERE id=?", (fid,))

    def set_file_source(self, fid: str, source_key: str | None) -> None:
        with closing_conn(self.path) as c:
            c.execute("UPDATE files SET source_key=? WHERE id=?", (source_key, fid))

    def set_file_row_count(self, fid: str, n: int) -> None:
        with closing_conn(self.path) as c:
            c.execute("UPDATE files SET row_count=? WHERE id=?", (n, fid))

    def update_file_path(self, fid: str, new_path: str) -> None:
        with closing_conn(self.path) as c:
            c.execute("UPDATE files SET stored_path=? WHERE id=?", (new_path, fid))

    def file_hash_seen_in_uploaded_batch(self, sha: str) -> bool:
        """Only warn while the earlier upload is still represented in active history."""
        with closing_conn(self.path) as c:
            r = c.execute("SELECT 1 FROM files f JOIN batches b ON b.id=f.batch_id "
                          "WHERE f.sha256=? AND b.state='uploaded' "
                          "AND EXISTS (SELECT 1 FROM import_history h "
                          "            WHERE h.batch_id=b.id AND h.active=1) LIMIT 1",
                          (sha,)).fetchone()
        return r is not None

    def delete_batch(self, bid: str) -> bool:
        """Delete one batch and all local rows that belong to it."""
        with closing_conn(self.path) as c:
            c.execute("DELETE FROM upload_groups WHERE batch_id=?", (bid,))
            c.execute("DELETE FROM transactions WHERE batch_id=?", (bid,))
            c.execute("DELETE FROM files WHERE batch_id=?", (bid,))
            c.execute("DELETE FROM import_history WHERE batch_id=?", (bid,))
            cur = c.execute("DELETE FROM batches WHERE id=?", (bid,))
            return cur.rowcount > 0

    # ── transactions ───────────────────────────────────────────────────────
    def replace_transactions(self, bid: str, txns: list[dict]) -> None:
        with closing_conn(self.path) as c:
            c.execute("DELETE FROM transactions WHERE batch_id=?", (bid,))
            c.executemany("INSERT INTO transactions(id,batch_id,seq,data) VALUES (?,?,?,?)",
                          [(t["id"], bid, t["seq"], json.dumps(t)) for t in txns])

    def list_transactions(self, bid: str) -> list[dict]:
        with closing_conn(self.path) as c:
            rows = c.execute("SELECT data FROM transactions WHERE batch_id=? ORDER BY seq", (bid,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def get_transaction(self, bid: str, tid: str) -> dict | None:
        with closing_conn(self.path) as c:
            r = c.execute("SELECT data FROM transactions WHERE batch_id=? AND id=?", (bid, tid)).fetchone()
        return json.loads(r["data"]) if r else None

    def save_transaction(self, bid: str, t: dict) -> None:
        with closing_conn(self.path) as c:
            c.execute("UPDATE transactions SET data=? WHERE batch_id=? AND id=?", (json.dumps(t), bid, t["id"]))

    def save_transactions(self, bid: str, txns: list[dict]) -> None:
        with closing_conn(self.path) as c:
            c.executemany("UPDATE transactions SET data=? WHERE batch_id=? AND id=?",
                          [(json.dumps(t), bid, t["id"]) for t in txns])

    # ── import history (duplicate protection) ──────────────────────────────
    def find_history(self, source_key: str, external_id: str, fingerprint: str) -> dict | None:
        with closing_conn(self.path) as c:
            if external_id:
                r = c.execute("SELECT * FROM import_history WHERE active=1 AND source_key=? AND external_id=? "
                              "LIMIT 1", (source_key, external_id)).fetchone()
                if r:
                    return {**dict(r), "matched_on": "external_id"}
            r = c.execute("SELECT * FROM import_history WHERE active=1 AND fingerprint=? LIMIT 1",
                          (fingerprint,)).fetchone()
        return {**dict(r), "matched_on": "fingerprint"} if r else None

    def add_history(self, source_key, external_id, fingerprint, batch_id, txn_id, group_id) -> None:
        with closing_conn(self.path) as c:
            c.execute("INSERT INTO import_history(source_key,external_id,fingerprint,batch_id,txn_id,"
                      "firefly_group_id,imported_at,active) VALUES (?,?,?,?,?,?,?,1)",
                      (source_key, external_id, fingerprint, batch_id, txn_id, group_id, now_iso()))

    def list_import_history(self, active_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM import_history"
        if active_only:
            sql += " WHERE active=1"
        sql += " ORDER BY imported_at DESC, id DESC"
        with closing_conn(self.path) as c:
            return [dict(r) for r in c.execute(sql)]

    def clear_import_history(self, *, source_key: str = "", batch_id: str = "") -> int:
        where, args = [], []
        if source_key:
            where.append("source_key=?")
            args.append(source_key)
        if batch_id:
            where.append("batch_id=?")
            args.append(batch_id)
        sql = "DELETE FROM import_history" + (" WHERE " + " AND ".join(where) if where else "")
        with closing_conn(self.path) as c:
            cur = c.execute(sql, args)
            return cur.rowcount

    def mark_history_checked(self, history_id: int, *, missing: bool) -> None:
        ts = now_iso()
        with closing_conn(self.path) as c:
            c.execute("UPDATE import_history SET synced_at=?, active=?, missing_at=? WHERE id=?",
                      (ts, 0 if missing else 1, ts if missing else None, history_id))

    def mark_history_group_checked(self, group_id: str, *, missing: bool) -> None:
        """Update every history row that remembers the same Firefly group."""
        ts = now_iso()
        with closing_conn(self.path) as c:
            c.execute("UPDATE import_history SET synced_at=?, active=?, missing_at=? "
                      "WHERE firefly_group_id=?",
                      (ts, 0 if missing else 1, ts if missing else None, group_id))

    def ensure_history(self, source_key, external_id, fingerprint, batch_id, txn_id, group_id) -> None:
        """Recreate a missing history row from the upload journal (sync self-heals)."""
        with closing_conn(self.path) as c:
            exists = c.execute("SELECT 1 FROM import_history WHERE batch_id=? AND txn_id=?",
                               (batch_id, txn_id)).fetchone()
            if exists:
                return
            c.execute("INSERT INTO import_history(source_key,external_id,fingerprint,batch_id,txn_id,"
                      "firefly_group_id,imported_at,active) VALUES (?,?,?,?,?,?,?,1)",
                      (source_key, external_id, fingerprint, batch_id, txn_id, group_id, now_iso()))

    def list_upload_history_groups(self) -> list[dict]:
        """Submitted upload-journal rows with enough transaction data to rebuild history."""
        with closing_conn(self.path) as c:
            rows = c.execute("SELECT g.batch_id, g.txn_id, g.firefly_group_id, t.data "
                             "FROM upload_groups g JOIN transactions t "
                             "ON t.batch_id=g.batch_id AND t.id=g.txn_id "
                             "WHERE g.firefly_group_id IS NOT NULL AND g.firefly_group_id<>'' "
                             "ORDER BY g.rowid").fetchall()
        return [dict(r) for r in rows]

    # ── UI setting overrides ───────────────────────────────────────────────
    def get_setting_overrides(self) -> dict[str, str]:
        with closing_conn(self.path) as c:
            return {r["name"]: r["value_json"] for r in c.execute("SELECT name,value_json FROM app_settings")}

    def set_setting_override(self, name: str, value_json: str) -> None:
        with closing_conn(self.path) as c:
            c.execute("INSERT INTO app_settings(name,value_json,updated_at) VALUES (?,?,?) "
                      "ON CONFLICT(name) DO UPDATE SET value_json=excluded.value_json, "
                      "updated_at=excluded.updated_at", (name, value_json, now_iso()))

    def delete_setting_override(self, name: str) -> None:
        with closing_conn(self.path) as c:
            c.execute("DELETE FROM app_settings WHERE name=?", (name,))

    def clear_setting_overrides(self) -> None:
        with closing_conn(self.path) as c:
            c.execute("DELETE FROM app_settings")

    # ── upload journal ─────────────────────────────────────────────────────
    def get_groups(self, bid: str) -> list[dict]:
        with closing_conn(self.path) as c:
            rows = c.execute("SELECT * FROM upload_groups WHERE batch_id=? ORDER BY rowid", (bid,)).fetchall()
        return [dict(r) for r in rows]

    def get_group(self, bid: str, tid: str) -> dict | None:
        with closing_conn(self.path) as c:
            r = c.execute("SELECT * FROM upload_groups WHERE batch_id=? AND txn_id=?", (bid, tid)).fetchone()
        return dict(r) if r else None

    def upsert_group(self, bid: str, tid: str, payload: dict, status: str = "pending") -> None:
        with closing_conn(self.path) as c:
            c.execute("INSERT INTO upload_groups(batch_id,txn_id,payload_json,status,updated_at)"
                      " VALUES (?,?,?,?,?) ON CONFLICT(batch_id,txn_id) DO UPDATE SET "
                      "payload_json=excluded.payload_json, status=excluded.status, error=NULL, "
                      "updated_at=excluded.updated_at",
                      (bid, tid, json.dumps(payload), status, now_iso()))

    def update_group(self, bid: str, tid: str, **fields: Any) -> None:
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k}=?" for k in fields)
        with closing_conn(self.path) as c:
            c.execute(f"UPDATE upload_groups SET {cols} WHERE batch_id=? AND txn_id=?",
                      [*fields.values(), bid, tid])

    def increment_attempts(self, bid: str, tid: str) -> None:
        with closing_conn(self.path) as c:
            c.execute("UPDATE upload_groups SET attempts=attempts+1 WHERE batch_id=? AND txn_id=?", (bid, tid))

    def recover_interrupted(self) -> int:
        """Groups left in 'sending' by a crash may or may not exist in Firefly -> 'uncertain'."""
        with closing_conn(self.path) as c:
            cur = c.execute("UPDATE upload_groups SET status='uncertain', updated_at=?, "
                            "error='Interrupted while sending; check Firefly before retrying.' "
                            "WHERE status='sending'", (now_iso(),))
            n = cur.rowcount
            c.execute("UPDATE batches SET state='partially_uploaded', updated_at=? WHERE state='uploading'",
                      (now_iso(),))
        return n
