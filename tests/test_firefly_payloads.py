import unittest
from decimal import Decimal

import settings
from firefly.transactions import PayloadError, build_group_payload
from processing import split_processing as sp
from processing.models import Transaction
from tests.fixtures import make_metadata


def base(**kw):
    d = dict(id="t1", batch_id="b", source_key="truist_checking", external_id="E1", date="2026-08-11",
             posted_date="2026-08-12", amount=Decimal("-12.50"), description="Coffee", txn_type="expense",
             account_id="1", counterparty="Cafe", category="Groceries")
    d.update(kw)
    return Transaction(**d)


class PayloadTests(unittest.TestCase):
    def setUp(self):
        self.meta = make_metadata()

    def test_expense(self):
        g = build_group_payload(base(), self.meta)
        e = g["transactions"][0]
        self.assertEqual(e["type"], "withdrawal")
        self.assertEqual((e["source_id"], e["destination_name"], e["amount"]), ("1", "Cafe", "12.50"))
        self.assertEqual(e["category_id"], "10")
        self.assertEqual(e["external_id"], "E1")
        self.assertTrue(e["date"].startswith("2026-08-11T00:00:00-04:00"))
        self.assertEqual(e["book_date"][:10], "2026-08-12")
        self.assertNotIn("group_title", g)
        self.assertFalse(g["apply_rules"])
        self.assertTrue(g["error_if_duplicate_hash"])

    def test_income(self):
        e = build_group_payload(base(txn_type="income", amount=Decimal("100")), self.meta)["transactions"][0]
        self.assertEqual((e["type"], e["destination_id"], e["source_name"]), ("deposit", "1", "Cafe"))

    def test_transfer_direction_from_sign(self):
        t = base(txn_type="transfer", other_account_id="2", category="", counterparty="")
        e = build_group_payload(t, self.meta)["transactions"][0]
        self.assertEqual((e["source_id"], e["destination_id"]), ("1", "2"))        # negative: leaves acct 1
        t.amount = Decimal("12.50")
        e = build_group_payload(t, self.meta)["transactions"][0]
        self.assertEqual((e["source_id"], e["destination_id"]), ("2", "1"))
        t.flip_direction = True
        e = build_group_payload(t, self.meta)["transactions"][0]
        self.assertEqual((e["source_id"], e["destination_id"]), ("1", "2"))
        self.assertNotIn("category_id", e)

    def test_transfer_same_account_rejected(self):
        with self.assertRaises(PayloadError):
            build_group_payload(base(txn_type="transfer", other_account_id="1"), self.meta)

    def test_split_group(self):
        t = base(splits=[sp.blank_split("7.50", "Food"), sp.blank_split("5.00", "Gift")])
        t.splits[0]["category"] = "Groceries"
        g = build_group_payload(t, self.meta)
        self.assertEqual(g["group_title"], "Coffee")
        self.assertEqual([e["amount"] for e in g["transactions"]], ["7.50", "5.00"])
        self.assertEqual(g["transactions"][0]["category_id"], "10")
        self.assertNotIn("category_id", g["transactions"][1])
        self.assertEqual(g["transactions"][0]["internal_reference"], g["transactions"][1]["internal_reference"])

    def test_unbalanced_split_rejected(self):
        t = base(splits=[sp.blank_split("7.50"), sp.blank_split("1.00")])
        with self.assertRaises(PayloadError):
            build_group_payload(t, self.meta)

    def test_reimbursement_tag(self):
        e = build_group_payload(base(reimbursement=True, tags=["Trip"]), self.meta)["transactions"][0]
        self.assertEqual(e["tags"], ["Trip", settings.REIMBURSEMENT_TAG])

    def test_budget_only_on_expense_and_unknown_ref(self):
        e = build_group_payload(base(budget="Monthly", bill="Rent"), self.meta)["transactions"][0]
        self.assertEqual((e["budget_id"], e["bill_id"]), ("20", "40"))
        with self.assertRaises(PayloadError):
            build_group_payload(base(category="Nope"), self.meta)

    def test_no_empty_values(self):
        e = build_group_payload(base(counterparty="", category=""), self.meta)["transactions"][0]
        for k in ("destination_name", "category_id", "notes", "tags", "budget_id"):
            self.assertNotIn(k, e)


if __name__ == "__main__":
    unittest.main()
