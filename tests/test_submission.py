import json
import unittest

from firefly.submission import Submitter
from services import summary as summ
from services.batch_service import ServiceError
from tests.base import AppTestCase
from tests import fixtures as fx


class SubmissionTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.sub = Submitter(self.repo, self.service, self.metadata, lambda: self.fake)

    def ready_batch(self, n=3, allow_warnings=True):
        p = fx.card_file(n, 0)
        bid = self.make_batch([(p, "truist_credit_card")])
        for t in self.service.load(bid):
            self.service.edit_transaction(bid, t.id, {"category": "Groceries", "counterparty": "Shop", "reviewed": True})
        self.service.to_validated(bid)
        self.repo.update_batch_settings(bid, allow_warnings=allow_warnings)
        return bid

    def test_nothing_sent_before_run(self):
        bid = self.ready_batch()
        info = self.sub.approve(bid)
        self.assertEqual((info["groups"], info["entries"]), (3, 3))
        self.assertEqual(self.fake.posts, [])
        self.assertEqual(self.repo.get_batch(bid)["state"], "approved")

    def test_full_success_verifies_and_records_history(self):
        bid = self.ready_batch()
        self.sub.approve(bid)
        out = self.sub.run(bid)
        self.assertEqual(out["remaining"], 0)
        self.assertEqual(len(self.fake.posts), 3)
        self.assertEqual(self.repo.get_batch(bid)["state"], "uploaded")
        self.assertTrue(all(g["verified"] == 1 for g in self.repo.get_groups(bid)))
        t = self.service.load(bid)[0]
        self.assertIsNotNone(self.repo.find_history(t.source_key, t.external_id, t.fingerprint))
        with self.assertRaises(ServiceError):                      # cannot be submitted twice
            self.sub.approve(bid)

    def test_blocking_errors_stop_approval(self):
        bid = self.ready_batch()
        t = self.service.load(bid)[0]
        self.service.edit_transaction(bid, t.id, {"category": "Nope"})
        self.service.to_validated(bid)
        with self.assertRaises(ServiceError):
            self.sub.approve(bid)
        self.assertEqual(self.fake.posts, [])

    def test_unreviewed_requires_explicit_choice(self):
        bid = self.ready_batch()
        t = self.service.load(bid)[0]
        self.service.edit_transaction(bid, t.id, {"reviewed": False})
        self.service.to_validated(bid)
        with self.assertRaises(ServiceError):
            self.sub.approve(bid)
        self.repo.update_batch_settings(bid, include_unreviewed=True)
        self.assertEqual(self.sub.approve(bid)["groups"], 3)

    def test_partial_failure_and_safe_retry(self):
        bid = self.ready_batch(4)
        names = [t.description for t in self.service.load(bid)]
        self.fake.reject_descriptions = {names[1]}
        self.fake.fail_after = 2                                  # connection dies after 2 successes
        self.sub.approve(bid)
        out = self.sub.run(bid)
        self.assertEqual(self.repo.get_batch(bid)["state"], "partially_uploaded")
        statuses = {g["txn_id"]: g["status"] for g in self.repo.get_groups(bid)}
        self.assertEqual(sorted(statuses.values()), ["failed", "submitted", "submitted", "uncertain"])
        self.assertEqual(len(self.fake.posts), 2)
        # fix: Firefly back, bad row edited
        self.fake.fail_after = None
        self.fake.reject_descriptions = set()
        bad = next(t for t, s in statuses.items() if s == "failed")
        self.service.edit_transaction(bid, bad, {"notes": "fixed"})
        sent_before = list(self.fake.posts)
        self.service.to_validated(bid)
        self.sub.approve(bid)
        self.sub.run(bid)
        self.assertEqual(len(self.fake.posts), 4)                  # only 2 more sent, none re-sent
        self.assertEqual(self.fake.posts[:2], sent_before)
        self.assertEqual(self.repo.get_batch(bid)["state"], "uploaded")
        # the uncertain retry had duplicate-hash protection forced on
        self.assertTrue(all(p["error_if_duplicate_hash"] for p in self.fake.posts))

    def test_submitted_groups_are_locked_from_editing(self):
        bid = self.ready_batch(2)
        self.fake.fail_after = 1
        self.sub.approve(bid)
        self.sub.run(bid)
        done = next(g["txn_id"] for g in self.repo.get_groups(bid) if g["status"] == "submitted")
        with self.assertRaises(ServiceError):
            self.service.edit_transaction(bid, done, {"notes": "x"})

    def test_lost_response_becomes_uncertain_then_duplicate_rejected(self):
        bid = self.ready_batch(1)
        t = self.service.load(bid)[0]
        self.fake.lost_response_for = {t.description}
        self.sub.approve(bid)
        self.sub.run(bid)
        g = self.repo.get_groups(bid)[0]
        self.assertEqual(g["status"], "uncertain")
        # Firefly really did create it; the retry is rejected as duplicate, not double-posted
        from firefly.api import FireflyAPIError
        self.fake.lost_response_for = set()
        orig = self.fake.post
        self.fake.post = lambda path, json: (_ for _ in ()).throw(FireflyAPIError(422, "Duplicate of transaction #100."))
        self.service.to_validated(bid)
        self.sub.approve(bid)
        self.sub.run(bid)
        self.assertEqual(self.repo.get_groups(bid)[0]["status"], "duplicate_rejected")
        self.assertEqual(self.repo.get_batch(bid)["state"], "uploaded")

    def test_recover_interrupted(self):
        bid = self.ready_batch(1)
        self.sub.approve(bid)
        tid = self.repo.get_groups(bid)[0]["txn_id"]
        self.repo.set_state(bid, "uploading")
        self.repo.update_group(bid, tid, status="sending")
        self.assertEqual(self.repo.recover_interrupted(), 1)
        self.assertEqual(self.repo.get_groups(bid)[0]["status"], "uncertain")
        self.assertEqual(self.repo.get_batch(bid)["state"], "partially_uploaded")

    def test_summary_totals_do_not_mix_transfers(self):
        bid = self.ready_batch(2)
        t = self.service.load(bid)[0]
        self.service.edit_transaction(bid, t.id, {"txn_type": "transfer", "other_account_id": "1"})
        s = summ.build_summary(self.service.load(bid), self.repo.list_files(bid))
        self.assertEqual(s["counts"]["transfer"], 1)
        self.assertEqual(s["counts"]["expense"], 1)


if __name__ == "__main__":
    unittest.main()
