import unittest
from decimal import Decimal

import settings
from processing import source_registry
from processing.csv_readers import SourceFormatError
from tests import fixtures as fx


def read(path, key):
    return source_registry.get_reader(key).read(path, path.name)


class CardTests(unittest.TestCase):
    def test_counts_and_signs(self):
        res = read(fx.card_file(), "truist_credit_card")
        self.assertEqual(len(res.transactions), 136)
        debits = [t for t in res.transactions if t.source_type == "Debit"]
        credits = [t for t in res.transactions if t.source_type == "Credit"]
        self.assertEqual((len(debits), len(credits)), (133, 3))
        self.assertTrue(all(t.amount < 0 for t in debits))
        self.assertTrue(all(t.amount > 0 for t in credits))
        self.assertEqual(debits[0].amount, Decimal("-10.25"))

    def test_dates_and_source_row_kept(self):
        t = read(fx.card_file(1, 0), "truist_credit_card").transactions[0]
        self.assertEqual((t.date, t.posted_date), ("2026-08-11", "2026-08-12"))
        self.assertEqual(t.source_row["Description"], "MERCHANT 0")
        self.assertEqual(set(t.source_row), set(fx.CARD_HEADER))

    def test_unknown_type_is_flagged_not_negated(self):
        p = fx.write_csv([["2026-08-12", "2026-08-11", "Mystery", "", "X", "9.00"]], fx.CARD_HEADER)
        t = read(p, "truist_credit_card").transactions[0]
        self.assertEqual(t.amount, Decimal("9.00"))
        self.assertTrue(any(f["code"] == "unknown_card_type" and f["level"] == "error" for f in t.flags))


class BankTests(unittest.TestCase):
    def test_checking(self):
        res = read(fx.checking_file(), "truist_checking")
        self.assertEqual(len(res.transactions), 20)
        first = res.transactions[0]
        self.assertEqual(first.amount, Decimal("-1465.00"))        # parentheses
        self.assertEqual(first.external_id, "1001")
        self.assertEqual(first.merchant, "Landlord")
        self.assertEqual(first.source_category, "Housing")
        self.assertEqual(first.source_extra["daily_posted_balance"], "$500.00")
        self.assertEqual(sum(t.source_type == "Debit" for t in res.transactions), 16)
        self.assertEqual(sum(t.source_type == "Credit" for t in res.transactions), 4)
        self.assertEqual(res.transactions[1].amount, Decimal("-1.50"))   # sign kept as exported

    def test_mma_has_interest(self):
        res = read(fx.mma_file(), "truist_mma")
        self.assertEqual(len(res.transactions), 15)
        self.assertEqual(res.transactions[-1].source_type, "Interest")

    def test_bad_amount_does_not_drop_row(self):
        p = fx.write_csv([["2026-08-12", "2026-08-11", "Debit", "", "X", "", "", "", "oops", ""]], fx.BANK_HEADER)
        res = read(p, "truist_checking")
        self.assertEqual(len(res.transactions), 1)
        self.assertIsNone(res.transactions[0].amount)

    def test_extra_columns_preserved(self):
        p = fx.write_csv([["2026-08-12", "2026-08-11", "Debit", "", "X", "", "", "", "1.00", "", "SURPRISE"]],
                         fx.BANK_HEADER + ["New column"])
        res = read(p, "truist_checking")
        self.assertEqual(res.transactions[0].source_row["New column"], "SURPRISE")
        self.assertIn("New column", res.unmapped_columns)

    def test_wrong_source_fails_visibly(self):
        with self.assertRaises(SourceFormatError) as cm:
            read(fx.card_file(2, 0), "truist_checking")
        self.assertIn("Full description", str(cm.exception))

    def test_detect_sources(self):
        self.assertEqual(source_registry.detect_sources(fx.card_file(1, 0)), ["truist_credit_card"])
        self.assertEqual(set(source_registry.detect_sources(fx.checking_file())), {"truist_checking", "truist_mma"})


class VenmoTests(unittest.TestCase):
    def setUp(self):
        self._orig = dict(settings.SOURCES["venmo"])
        settings.SOURCES["venmo"]["funding_source_accounts"] = {"truist checking": "Truist Checking"}

    def tearDown(self):
        settings.SOURCES["venmo"].clear()
        settings.SOURCES["venmo"].update(self._orig)

    def test_venmo(self):
        res = read(fx.venmo_file(), "venmo")
        self.assertEqual(len(res.skipped), 2)                               # no-ID rows skipped, visibly
        real = [t for t in res.transactions if not t.generated]
        self.assertEqual(len(real), 2)
        self.assertEqual(real[0].amount, Decimal("-25.00"))
        self.assertEqual((real[0].date, real[0].time), ("2026-08-12", "10:30:05"))   # -4h
        self.assertEqual(real[0].description, "Pizza 🍕 - Me --> Pal")
        gen = [t for t in res.transactions if t.generated]
        self.assertEqual(len(gen), 1)                                       # only the bank-funded payment
        self.assertEqual(gen[0].external_id, "111 Transfer")
        self.assertEqual(gen[0].amount, Decimal("25.00"))
        self.assertEqual(gen[0].hints["other_account_name"], "Truist Checking")


if __name__ == "__main__":
    unittest.main()
