import unittest
from decimal import Decimal

from processing import normalization as n


class MoneyTests(unittest.TestCase):
    def test_formats(self):
        cases = {"$1,465.00": "1465.00", "($1465.00)": "-1465.00", "-$5": "-5", "- $25.00": "-25.00",
                 "+ $25.00": "25.00", "12.5-": "-12.5", "0": "0", "1,000.5": "1000.5", "\u2212$3": "-3"}
        for raw, want in cases.items():
            self.assertEqual(n.parse_money(raw), Decimal(want), raw)

    def test_blank_and_garbage(self):
        for bad in ("", "  ", None, "abc", "1.2.3", "12.34567"):
            with self.assertRaises(n.NormalizationError, msg=repr(bad)):
                n.parse_money(bad)

    def test_money_is_decimal(self):
        self.assertIsInstance(n.parse_money("1.10"), Decimal)
        self.assertEqual(n.money_str(Decimal("2.5")), "2.50")


class DateTests(unittest.TestCase):
    def test_explicit_formats_in_order(self):
        self.assertEqual(str(n.parse_date("08/11/2026", ["%Y-%m-%d", "%m/%d/%Y"])), "2026-08-11")
        self.assertEqual(str(n.parse_date("2026-08-11", ["%Y-%m-%d", "%m/%d/%Y"])), "2026-08-11")

    def test_invalid(self):
        with self.assertRaises(n.NormalizationError):
            n.parse_date("13/45/2026", ["%m/%d/%Y"])
        with self.assertRaises(n.NormalizationError):
            n.parse_date("", ["%Y-%m-%d"])

    def test_datetime_offset(self):
        dt = n.parse_datetime("2026-08-12T02:30:00", ["%Y-%m-%dT%H:%M:%S"], -4)
        self.assertEqual(dt.isoformat(), "2026-08-11T22:30:00")


class TextTests(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(n.clean_text("  Pizza \ufffd\ufffd   night\x00 "), "Pizza night")
        self.assertEqual(n.clean_text(None), "")
        self.assertEqual(n.clean_text("Café ☕"), "Café ☕")

    def test_fingerprint_stable_and_occurrence_sensitive(self):
        v = {"source_key": "a", "date": "2026-01-01", "amount": "1.00", "description": "x"}
        self.assertEqual(n.make_fingerprint(v, 0), n.make_fingerprint(v, 0))
        self.assertNotEqual(n.make_fingerprint(v, 0), n.make_fingerprint(v, 1))


if __name__ == "__main__":
    unittest.main()
