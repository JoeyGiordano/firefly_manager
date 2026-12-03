import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import settings
from core import settings_store
from firefly.submission import Submitter
from review.app import create_app
from services import summary as summ
from services.history_service import HistoryService
from tests import fixtures as fx
from tests.base import AppTestCase


def upload_one_case(tc: AppTestCase, n: int = 2):
    """Create and fully upload a synthetic batch; return (batch_id, csv_path)."""
    p = fx.card_file(n, 0)
    bid = tc.make_batch([(p, "truist_credit_card")])
    for t in tc.service.load(bid):
        tc.service.edit_transaction(bid, t.id,
                                    {"category": "Groceries", "counterparty": "Shop", "reviewed": True})
    tc.service.to_validated(bid)
    tc.repo.update_batch_settings(bid, allow_warnings=True)
    sub = Submitter(tc.repo, tc.service, tc.metadata, lambda: tc.fake)
    sub.approve(bid)
    sub.run(bid)
    return bid, p


class HistoryTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.hsvc = HistoryService(self.repo, lambda: self.fake)

    def test_sync_marks_missing_groups_inactive(self):
        bid, _ = upload_one_case(self)
        self.assertEqual(len(self.repo.list_import_history()), 2)
        out = self.hsvc.sync()
        self.assertEqual((out["present"], out["missing"]), (2, 0))
        self.fake.groups.clear()                                  # simulate Firefly purge
        out = self.hsvc.sync()
        self.assertEqual((out["present"], out["missing"]), (0, 2))
        t = self.service.load(bid)[0]
        self.assertIsNone(self.repo.find_history(t.source_key, t.external_id, t.fingerprint))

    def test_clear_history_removes_rows(self):
        bid, _ = upload_one_case(self, 1)
        self.assertEqual(self.hsvc.clear(batch_id=bid)["removed"], 1)
        self.assertEqual(self.repo.list_import_history(), [])
        self.assertIsNone(self.repo.get_batch(bid))

    def test_sync_rechecks_inactive_rows_and_rebuilds_cleared_history(self):
        bid, _ = upload_one_case(self, 2)
        present_groups = dict(self.fake.groups)
        self.fake.groups.clear()                                  # simulate Firefly purge
        self.assertEqual(self.hsvc.sync()["missing"], 2)
        again = self.hsvc.sync()                                  # inactive rows are checked too
        self.assertEqual((again["checked"], again["missing"]), (2, 2))

        self.fake.groups.update(present_groups)                   # Firefly has them again
        self.repo.clear_import_history()                          # history forgotten, batch kept
        rebuilt = self.hsvc.sync()                                # rebuild from upload journal
        self.assertEqual((rebuilt["checked"], rebuilt["present"]), (2, 2))
        self.assertEqual(len(self.repo.list_import_history()), 2)

    def test_full_clear_removes_completed_import_and_file_warning(self):
        bid, p = upload_one_case(self, 1)
        newbid = self.make_batch([(p, "truist_credit_card")])
        self.assertIsNotNone(self.repo.get_batch(bid))
        out = self.hsvc.clear()
        self.assertEqual(out["batches"], 1)
        self.assertIsNone(self.repo.get_batch(bid))
        self.assertIsNotNone(self.repo.get_batch(newbid))

        nid = self.service.create_batch()
        info = self.service.add_file(nid, p.name, p.read_bytes())
        self.assertEqual(info["warnings"], [])

    def test_ignore_and_dismiss_history_flags(self):
        _, p = upload_one_case(self, 2)
        newbid = self.make_batch([(p, "truist_credit_card")])
        self.assertEqual(self._history_ids(newbid), {t.id for t in self.service.load(newbid)})

        self.repo.update_batch_settings(newbid, ignore_import_history=True)
        self.service.refresh_history_flags(newbid)
        self.assertEqual(self._history_ids(newbid), set())

        txns = self.service.load(newbid)
        self.repo.update_batch_settings(newbid, ignore_import_history=False,
                                        dismissed_history_ids=[txns[0].id])
        self.service.refresh_history_flags(newbid)
        self.assertEqual(self._history_ids(newbid), {txns[1].id})

    def test_history_duplicates_get_their_own_gate_decision(self):
        _, p = upload_one_case(self, 1)
        bid = self.make_batch([(p, "truist_credit_card")])
        txns = self.service.load(bid)
        s = summ.build_summary(txns, self.repo.list_files(bid))
        self.assertEqual(s["history_duplicates"], 1)
        history_msg = next(m for m in txns[0].all_messages if m["code"] == "duplicate_history")
        self.assertIn("Firefly was not checked", history_msg["text"])
        self.assertEqual(sum(1 for m in txns[0].all_messages
                             if m["level"] == "warning" and m["code"] == "duplicate_history"), 1)
        b = self.repo.get_batch(bid)
        gate = summ.evaluate_gate(s, b["settings"], firefly_ok=True, batch_state=b["state"])
        self.assertTrue(any("local-history" in x for x in gate["needs_decision"]))
        self.repo.update_batch_settings(bid, allow_warnings=True)
        b = self.repo.get_batch(bid)
        gate = summ.evaluate_gate(s, b["settings"], firefly_ok=True, batch_state=b["state"])
        self.assertFalse(any("local-history" in x for x in gate["needs_decision"]))

    def _history_ids(self, bid: str) -> set[str]:
        return {t.id for t in self.service.load(bid)
                if any(m.get("code") == "duplicate_history" for m in t.all_messages)}


class HistoryWebTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.app = create_app(repo=self.repo, client_factory=lambda: self.fake, secret_key=b"k" * 32)
        self.c = self.app.test_client()
        self.c.get("/")
        with self.c.session_transaction() as s:
            self.h = {settings.CSRF_HEADER_NAME: s[settings.CSRF_SESSION_KEY]}

    def tearDown(self):
        settings_store.reset_all(self.repo)
        super().tearDown()

    def test_settings_page_and_api(self):
        page = self.c.get("/settings")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b'id="expandSettings"', page.data)
        self.assertIn(b'id="collapseSettings"', page.data)
        data = self.c.get("/api/settings").get_json()["settings"]
        self.assertTrue(any(i["name"] == "UI_APP_NAME" for i in data))
        r = self.c.put("/api/settings/UI_APP_NAME", headers=self.h, json={"value": "UI Test"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(settings.UI_APP_NAME, "UI Test")
        self.assertIn(b"UI Test", self.c.get("/").data)
        r = self.c.delete("/api/settings/UI_APP_NAME", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(settings.UI_APP_NAME, settings_store.DEFAULTS["UI_APP_NAME"])

    def test_history_routes(self):
        uploaded, p = upload_one_case(self, 1)
        openbid = self.make_batch([(p, "truist_credit_card")])
        self.assertEqual(len(self._history_ids(openbid)), 1)
        self.assertIn(f'data-delete-batch="{openbid}"'.encode(), self.c.get("/").data)
        self.assertEqual(self.c.post("/api/history/clear", headers=self.h, json={}).status_code, 400)
        r = self.c.post("/api/history/sync", headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()["present"], 1)
        r = self.c.post("/api/history/clear", headers=self.h, json={"confirm": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["removed"], 1)
        self.assertEqual(r.get_json()["batches"], 1)
        self.assertIsNone(self.repo.get_batch(uploaded))
        self.assertEqual(self.c.get("/api/history").get_json()["total"], 0)
        self.assertEqual(self._history_ids(openbid), set())

        # The in-progress batch can be deleted explicitly, independent of history.
        r = self.c.delete(f"/api/batches/{openbid}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertIsNone(self.repo.get_batch(openbid))

    def test_final_settings_toggle_refreshes_flags(self):
        _, p = upload_one_case(self, 1)
        bid = self.make_batch([(p, "truist_credit_card")])
        tid = self.service.load(bid)[0].id
        self.assertEqual(len(self._history_ids(bid)), 1)
        page = self.c.get(f"/batches/{bid}/finalize")
        self.assertEqual(page.status_code, 200, page.get_data(as_text=True)[:400])
        self.assertIn(b"Dismiss history warning", page.data)
        r = self.c.put(f"/api/batches/{bid}/final-settings", headers=self.h,
                       json={"ignore_import_history": True})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self._history_ids(bid), set())
        r = self.c.put(f"/api/batches/{bid}/final-settings", headers=self.h,
                       json={"ignore_import_history": False, "dismissed_history_ids": [tid]})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self._history_ids(bid), set())

    def _history_ids(self, bid: str) -> set[str]:
        return {t.id for t in self.service.load(bid)
                if any(m.get("code") == "duplicate_history" for m in t.all_messages)}


class HistoryMigrationTests(unittest.TestCase):
    def test_old_history_schema_gains_sync_columns(self):
        path = Path(tempfile.mkdtemp()) / "old.db"
        with closing(sqlite3.connect(path)) as c:
            c.execute("CREATE TABLE import_history (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                      "source_key TEXT NOT NULL, external_id TEXT, fingerprint TEXT NOT NULL, "
                      "batch_id TEXT NOT NULL, txn_id TEXT NOT NULL, firefly_group_id TEXT, "
                      "imported_at TEXT NOT NULL)")
            c.execute("INSERT INTO import_history(source_key,external_id,fingerprint,batch_id,txn_id,"
                      "firefly_group_id,imported_at) VALUES ('src','','fp','batch','txn','gid','2026-01-01')")
            c.commit()
        from storage.repository import Repository
        repo = Repository(path)
        row = repo.list_import_history()[0]
        self.assertEqual(row["active"], 1)
        self.assertIsNone(row["synced_at"])
        self.assertIsNone(row["missing_at"])
        self.assertIsNotNone(repo.find_history("src", "", "fp"))


if __name__ == "__main__":
    unittest.main()
