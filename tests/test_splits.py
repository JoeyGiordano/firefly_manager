import unittest
from decimal import Decimal

from processing import split_processing as sp
from processing.models import Transaction


def txn(amount="-100.00", splits=()):
    return Transaction(id="t1", amount=Decimal(amount), description="Costco", splits=list(splits))


class SplitTests(unittest.TestCase):
    def test_balanced(self):
        t = txn(splits=[sp.blank_split("60.00"), sp.blank_split("40.00")])
        self.assertTrue(sp.is_balanced(t))
        self.assertEqual(sp.remaining(t), Decimal("0.00"))

    def test_unbalanced_and_remaining(self):
        t = txn(splits=[sp.blank_split("60.00"), sp.blank_split("30.00")])
        self.assertFalse(sp.is_balanced(t))
        self.assertEqual(sp.remaining(t), Decimal("10.00"))

    def test_decimal_exactness(self):
        t = txn("-0.30", [sp.blank_split("0.10"), sp.blank_split("0.20")])
        self.assertTrue(sp.is_balanced(t))        # would fail with floats

    def test_entries_default_single(self):
        e = sp.entries_for(txn())
        self.assertEqual(len(e), 1)
        self.assertEqual(e[0]["amount"], Decimal("100.00"))

    def test_entries_inherit_description(self):
        t = txn(splits=[sp.blank_split("60.00"), sp.blank_split("40.00", "Gas")])
        self.assertEqual([e["description"] for e in sp.entries_for(t)], ["Costco", "Gas"])

    def test_clean_splits_coerces(self):
        out = sp.clean_splits([{"amount": 5, "tags": [" a ", ""], "evil": "x"}])
        self.assertEqual(out[0]["amount"], "5")
        self.assertEqual(out[0]["tags"], ["a"])
        self.assertNotIn("evil", out[0])


if __name__ == "__main__":
    unittest.main()
