import unittest
from decimal import Decimal
from unittest import mock

import settings
from processing import split_processing as sp
from services.batch_service import ServiceError
from tests.base import AppTestCase
from tests import fixtures as fx


class PrepareTests(AppTestCase):
    def test_prepare_three_files(self):
        bid = self.make_batch([(fx.card_file(), "truist_credit_card"), (fx.checking_file(), "truist_checking"),
                               (fx.mma_file(), "truist_mma")])
        txns = self.service.load(bid)
        self.assertEqual(len(txns), 136 + 20 + 15)
        self.assertEqual(self.repo.get_batch(bid)["state"], "reviewing")
        self.assertEqual({t.account_id for t in txns}, {"1", "2", "3"})

    def test_type_suggestions(self):
        bid = self.make_batch([(fx.card_file(1, 1), "truist_credit_card"), (fx.mma_file(), "truist_mma")])
        by_desc = {t.description: t for t in self.service.load(bid)}
        self.assertEqual(by_desc["MERCHANT 0"].txn_type, "expense")
        self.assertEqual(by_desc["REFUND 0"].txn_type, "income")
        self.assertEqual(by_desc["INTEREST PAID"].txn_type, "income")
        self.assertEqual(by_desc["INTEREST PAID"].field_origin["txn_type"], "suggested")

    def test_uncertain_category_left_blank_and_transfer_only_flagged(self):
        bid = self.make_batch([(fx.mma_file(), "truist_mma")])
        t = next(t for t in self.service.load(bid) if t.description.startswith("ONLINE TRANSFER"))
        self.assertEqual(t.category, "")
        self.assertEqual(t.txn_type, "expense")               # not silently turned into a transfer
        self.assertTrue(any(f["code"] == "possible_transfer" for f in t.flags))

    def test_category_rules_apply_only_if_category_exists(self):
        rules = {**settings.CATEGORIZATION, "merchant_exact": {"Landlord": "Housing", "Store": "Nonexistent"}}
        with mock.patch.object(settings, "CATEGORIZATION", rules):
            bid = self.make_batch([(fx.checking_file(), "truist_checking")])
        txns = self.service.load(bid)
        self.assertEqual(txns[0].category, "Housing")
        self.assertEqual(txns[1].category, "")
        self.assertTrue(any(f["code"] == "category_missing" for f in txns[1].flags))

    def test_before_tracking_start_auto_excluded(self):
        p = fx.write_csv([["2026-08-01", "2026-08-01", "Debit", "", "OLD", "1.00"]], fx.CARD_HEADER)
        bid = self.make_batch([(p, "truist_credit_card")])
        t = self.service.load(bid)[0]
        self.assertTrue(t.excluded)

    def test_cross_file_transfer_match_flagged(self):
        a = fx.write_csv([["2026-08-12", "2026-08-12", "Debit", "", "TO MMA", "", "", "", "-50.00", ""]], fx.BANK_HEADER)
        b = fx.write_csv([["2026-08-12", "2026-08-12", "Credit", "", "FROM CHK", "", "", "", "50.00", ""]], fx.BANK_HEADER)
        bid = self.make_batch([(a, "truist_checking"), (b, "truist_mma")])
        for t in self.service.load(bid):
            self.assertTrue(any(f["code"] == "transfer_match" for f in t.flags))
            self.assertNotEqual(t.txn_type, "transfer")

    def test_duplicate_ids_in_batch_block(self):
        p = fx.write_csv([["2026-08-12", "2026-08-12", "Debit", "77", "A", "", "", "", "-1.00", ""],
                          ["2026-08-12", "2026-08-12", "Debit", "77", "B", "", "", "", "-2.00", ""]], fx.BANK_HEADER)
        bid = self.make_batch([(p, "truist_checking")])
        self.assertTrue(all(any(m["code"] == "duplicate_in_batch" for m in t.all_messages) for t in self.service.load(bid)))

    def test_identical_rows_are_not_duplicates_of_each_other(self):
        row = ["2026-08-12", "2026-08-12", "Debit", "", "COFFEE", "", "", "", "-3.00", ""]
        bid = self.make_batch([(fx.write_csv([row, row], fx.BANK_HEADER), "truist_checking")])
        a, b = self.service.load(bid)
        self.assertNotEqual(a.fingerprint, b.fingerprint)
        self.assertFalse(any(m["level"] == "error" and m["code"].startswith("dup") for m in a.all_messages))

    def test_wrong_source_rejected_at_assignment(self):
        bid = self.service.create_batch()
        p = fx.card_file(1, 0)
        fid = self.service.add_file(bid, p.name, p.read_bytes())["id"]
        with self.assertRaises(ServiceError):
            self.service.set_file_source(bid, fid, "truist_checking")

    def test_non_csv_and_duplicate_file_rejected(self):
        bid = self.service.create_batch()
        with self.assertRaises(ServiceError):
            self.service.add_file(bid, "x.exe", b"abc")
        p = fx.card_file(1, 0)
        self.service.add_file(bid, p.name, p.read_bytes())
        with self.assertRaises(ServiceError):
            self.service.add_file(bid, p.name, p.read_bytes())


class EditTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.bid = self.make_batch([(fx.card_file(2, 0), "truist_credit_card")])
        self.tid = self.service.load(self.bid)[0].id

    def test_edit_persists_and_marks_user_origin(self):
        t = self.service.edit_transaction(self.bid, self.tid, {"category": "Groceries", "notes": "hi"})
        again = self.service.load(self.bid)[0]
        self.assertEqual((again.category, again.notes), ("Groceries", "hi"))
        self.assertEqual(again.field_origin["category"], "user")
        self.assertNotIn("no_category", {m["code"] for m in again.messages})

    def test_type_change_clears_irrelevant_fields(self):
        self.service.edit_transaction(self.bid, self.tid, {"budget": "Monthly"})
        t = self.service.edit_transaction(self.bid, self.tid, {"txn_type": "transfer", "other_account_id": "2"})
        self.assertEqual((t.budget, t.category, t.counterparty), ("", "", ""))
        t = self.service.edit_transaction(self.bid, self.tid, {"txn_type": "expense"})
        self.assertEqual(t.other_account_id, "")

    def test_rejects_unknown_field_and_bad_values(self):
        for bad in ({"id": "x"}, {"batch_id": "x"}, {"amount": "abc"}, {"date": "13/13/2026"}, {"txn_type": "gift"}):
            with self.assertRaises(ServiceError):
                self.service.edit_transaction(self.bid, self.tid, bad)

    def test_all_visible_fields_can_be_edited(self):
        t = self.service.edit_transaction(self.bid, self.tid, {
            "imported_at": "2026-11-30T12:34:56", "fingerprint": "abc123",
            "source_row.Check/Serial #": "999", "source_extra.note": "kept",
            "generated": True,
            "hints": '{"x": 1}', "suggestions": '{"category": "Groceries"}',
            "normalized": '{"amount": "1.00"}', "flags": '[{"level": "info", "text": "checked"}]',
            "field_origin": '{"category": "user"}'})
        self.assertEqual(t.fingerprint, "abc123")
        self.assertEqual(t.source_row["Check/Serial #"], "999")
        self.assertEqual(t.source_extra["note"], "kept")
        self.assertTrue(t.generated)
        self.assertEqual(t.hints, {"x": 1})
        self.assertEqual(t.suggestions["category"], "Groceries")
        self.assertEqual(t.flags[0]["text"], "checked")
        again = self.service.load(self.bid)[0]
        self.assertEqual((again.imported_at, again.field_origin["category"]),
                         ("2026-11-30T12:34:56", "user"))

    def test_json_fields_reject_wrong_shape(self):
        for bad in ({"hints": "[]"}, {"flags": '{"a": 1}'}, {"suggestions": "not json"}):
            with self.assertRaises(ServiceError):
                self.service.edit_transaction(self.bid, self.tid, bad)

    def test_splits_edit_and_validation(self):
        t = self.service.edit_transaction(self.bid, self.tid, {"splits": [{"amount": "5"}, {"amount": "3"}]})
        self.assertIn("unbalanced_split", {m["code"] for m in t.messages})
        total = abs(t.amount)
        t = self.service.edit_transaction(self.bid, self.tid, {"splits": [{"amount": str(total - 1)}, {"amount": "1"}]})
        self.assertNotIn("unbalanced_split", {m["code"] for m in t.messages})
        t = self.service.edit_transaction(self.bid, self.tid, {"splits": []})
        self.assertEqual(t.splits, [])

    def test_progress_counts(self):
        self.service.edit_transaction(self.bid, self.tid, {"reviewed": True})
        p = self.service.progress(self.service.load(self.bid))
        self.assertEqual((p["total"], p["reviewed"], p["needs_review"]), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
