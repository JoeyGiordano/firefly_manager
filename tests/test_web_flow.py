"""End-to-end through the Flask test client (fake Firefly, temp dirs)."""
import io
import unittest

import settings
from review.app import create_app
from tests.base import AppTestCase
from tests import fixtures as fx


class WebFlowTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.app = create_app(repo=self.repo, client_factory=lambda: self.fake, secret_key=b"k" * 32)
        self.c = self.app.test_client()
        self.c.get("/")                                           # establishes session + CSRF
        with self.c.session_transaction() as s:
            self.h = {settings.CSRF_HEADER_NAME: s[settings.CSRF_SESSION_KEY]}

    def post(self, url, **kw):
        headers = {**self.h, **kw.pop("headers", {})}
        return self.c.post(url, headers=headers, **kw)

    def test_security(self):
        self.assertEqual(self.c.post("/api/batches/x/cancel").status_code, 403)               # no CSRF
        self.assertEqual(self.c.get("/", headers={"Host": "evil.example.com"}).status_code, 400)
        self.assertEqual(self.post("/api/batches/x/cancel", headers={"Origin": "http://evil.com"}).status_code, 403)
        r = self.c.get("/")
        self.assertIn("default-src 'none'", r.headers["Content-Security-Policy"])
        self.assertNotIn("FIREFLY_TOKEN", r.get_data(as_text=True))

    def test_null_origin_still_needs_csrf(self):
        self.assertEqual(self.c.post("/batches", headers={"Origin": "null"}).status_code, 403)

    def test_null_origin_with_csrf_is_allowed(self):
        r = self.post("/batches", headers={"Origin": "null"},
                      data={"csrf_token": self.h[settings.CSRF_HEADER_NAME]})
        self.assertEqual(r.status_code, 302)

    def test_configured_origin_with_csrf_is_allowed(self):
        old = settings.ALLOWED_ORIGIN_HOSTS
        settings.ALLOWED_ORIGIN_HOSTS = ("preview.example",)
        try:
            r = self.post("/batches", headers={"Origin": "https://preview.example"},
                          data={"csrf_token": self.h[settings.CSRF_HEADER_NAME]})
            self.assertEqual(r.status_code, 302)
        finally:
            settings.ALLOWED_ORIGIN_HOSTS = old

    def test_pages_render(self):
        r = self.c.get("/")
        self.assertIn(b"Connected to Firefly", r.data)
        self.assertEqual(self.c.get("/theme.css").status_code, 200)
        cfg = self.c.get("/api/config").get_json()
        self.assertIn("reviewed_next", cfg["shortcuts"])
        self.assertIn("category", cfg["editor_fields"])
        self.assertEqual(cfg["editor_labels"]["txn_type"], "Transaction type")
        self.assertIn("hints", cfg["editor_json_fields"])
        self.assertIn("%H:%M:%S", cfg["label_upload_format"])

    def test_full_flow(self):
        r = self.post("/batches", data={"csrf_token": self.h[settings.CSRF_HEADER_NAME]})
        self.assertEqual(r.status_code, 302)
        bid = r.headers["Location"].split("/")[2]
        p = fx.card_file(3, 1)
        r = self.post(f"/api/batches/{bid}/files", data={"files": (io.BytesIO(p.read_bytes()), "card.csv")},
                      content_type="multipart/form-data")
        f = r.get_json()["files"][0]
        self.assertEqual(f["detected_sources"], ["truist_credit_card"])
        self.assertEqual(self.c.put(f"/api/batches/{bid}/files/{f['id']}/source", headers=self.h,
                                    json={"source_key": "truist_checking"}).status_code, 400)   # wrong source
        self.c.put(f"/api/batches/{bid}/files/{f['id']}/source", headers=self.h, json={"source_key": "truist_credit_card"})
        r = self.post(f"/api/batches/{bid}/prepare")
        self.assertEqual(r.get_json()["count"], 4)
        self.assertEqual(self.c.get(f"/batches/{bid}/review").status_code, 200)

        data = self.c.get(f"/api/batches/{bid}/transactions").get_json()
        self.assertEqual(len(data["transactions"]), 4)
        self.assertNotIn("token", str(data).lower())
        for t in data["transactions"]:
            r = self.c.patch(f"/api/batches/{bid}/transactions/{t['id']}", headers=self.h,
                             json={"changes": {"category": "Groceries", "reviewed": True}})
            self.assertEqual(r.status_code, 200)
        bad = self.c.patch(f"/api/batches/{bid}/transactions/{data['transactions'][0]['id']}", headers=self.h,
                           json={"changes": {"amount": "nope"}})
        self.assertEqual(bad.status_code, 400)

        self.assertEqual(self.post(f"/api/batches/{bid}/complete").status_code, 200)
        page = self.c.get(f"/batches/{bid}/finalize")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Upload 4 transactions", page.data)
        # warnings (no counterparty is off by default; reviewed) -> only needs allow_warnings if any
        self.c.put(f"/api/batches/{bid}/final-settings", headers=self.h, json={"allow_warnings": True})
        self.assertEqual(self.fake.posts, [])                                   # nothing sent so far
        self.assertEqual(self.post(f"/api/batches/{bid}/upload", json={}).status_code, 400)   # needs confirm
        self.assertEqual(self.fake.posts, [])
        r = self.post(f"/api/batches/{bid}/upload", json={"confirm": True})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(len(self.fake.posts), 4)
        stamped = self.repo.get_batch(bid)["label"]
        self.assertRegex(stamped, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        self.assertTrue(self.repo.get_batch(bid)["settings"]["label_overridden"])
        res = self.c.get(f"/batches/{bid}/result")
        self.assertIn(b"Upload complete", res.data)
        self.assertEqual(self.post(f"/api/batches/{bid}/upload", json={"confirm": True}).status_code, 409)
        self.assertEqual(len(self.fake.posts), 4)

    def test_batch_label_override(self):
        bid = self.make_batch([(fx.card_file(2, 0), "truist_credit_card")])
        for t in self.service.load(bid):
            self.service.edit_transaction(bid, t.id, {"reviewed": True})
        self.service.to_validated(bid)
        r = self.c.put(f"/api/batches/{bid}/final-settings", headers=self.h,
                       json={"label": "Manual batch", "label_overridden": True, "allow_warnings": True})
        self.assertEqual(r.status_code, 200)
        r = self.post(f"/api/batches/{bid}/upload", json={"confirm": True})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(self.repo.get_batch(bid)["label"], "Manual batch")

    def test_firefly_down_message(self):
        self.fake.available = False
        self.metadata._cache = None
        r = self.c.get("/")
        self.assertIn(b"Cannot use Firefly yet", r.data)

    def test_description_is_escaped(self):
        p = fx.write_csv([["2026-08-12", "2026-08-12", "Debit", "", "<script>alert(1)</script>", "1.00"]], fx.CARD_HEADER)
        bid = self.make_batch([(p, "truist_credit_card")])
        self.service.to_validated(bid)
        html = self.c.get(f"/batches/{bid}/finalize").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
