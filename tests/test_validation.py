import unittest
from decimal import Decimal

from processing import split_processing as sp, validation
from processing.models import Transaction
from tests.fixtures import make_metadata


def good(**kw):
    d = dict(id="t", date="2026-08-11", posted_date="2026-08-12", amount=Decimal("-5"), description="x",
             txn_type="expense", account_id="1", category="Groceries")
    d.update(kw)
    return Transaction(**d)


def codes(t, level=None):
    return {m["code"] for m in validation.validate_transaction(t, make_metadata()) if level in (None, m["level"])}


class ValidationTests(unittest.TestCase):
    meta = None

    def test_clean_transaction_has_no_errors(self):
        self.assertEqual(codes(good(), "error"), set())

    def test_required_fields(self):
        self.assertIn("missing_date", codes(good(date=""), "error"))
        self.assertIn("missing_amount", codes(good(amount=None), "error"))
        self.assertIn("zero_amount", codes(good(amount=Decimal(0)), "error"))
        self.assertIn("missing_account", codes(good(account_id=""), "error"))
        self.assertIn("unknown_account", codes(good(account_id="99"), "error"))
        self.assertIn("missing_type", codes(good(txn_type=""), "error"))
        self.assertIn("missing_description", codes(good(description=" "), "error"))

    def test_unknown_references(self):
        self.assertIn("unknown_category", codes(good(category="Zzz"), "error"))
        self.assertIn("unknown_tag", codes(good(tags=["Zzz"]), "error"))
        self.assertNotIn("unknown_tag", codes(good(tags=["Reimbursement"], reimbursement=True), "error"))

    def test_transfer_rules(self):
        self.assertIn("missing_transfer_account", codes(good(txn_type="transfer"), "error"))
        self.assertIn("transfer_same_account", codes(good(txn_type="transfer", other_account_id="1"), "error"))
        self.assertEqual(codes(good(txn_type="transfer", other_account_id="2", category=""), "error"), set())

    def test_split_rules(self):
        t = good(amount=Decimal("-10"), splits=[sp.blank_split("6"), sp.blank_split("3")])
        self.assertIn("unbalanced_split", codes(t, "error"))
        t.splits[1]["amount"] = "4"
        self.assertNotIn("unbalanced_split", codes(t, "error"))
        self.assertIn("split_too_few", codes(good(amount=Decimal("-10"), splits=[sp.blank_split("10")]), "error"))
        self.assertIn("split_bad_amount", codes(good(amount=Decimal("-10"), splits=[sp.blank_split("0"), sp.blank_split("10")]), "error"))

    def test_warnings(self):
        self.assertIn("no_category", codes(good(category=""), "warning"))
        self.assertIn("sign_expense_positive", codes(good(amount=Decimal("5")), "warning"))
        self.assertIn("missing_posted_date", codes(good(posted_date=""), "warning"))
        self.assertIn("before_tracking_start", codes(good(date="2026-08-01"), "warning"))
        self.assertIn("unusual_amount", codes(good(amount=Decimal("-99999")), "warning"))

    def test_excluded_rows_are_not_validated(self):
        self.assertEqual(codes(good(date="", excluded=True)), set())


if __name__ == "__main__":
    unittest.main()
