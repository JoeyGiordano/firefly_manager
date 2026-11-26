"""
Truist Credit Card (…9551).

The export lists positive amounts for BOTH 'Debit' and 'Credit' rows, so the
sign comes from the Transaction Type (settings: sign_by_type), never from a
blind negation of every amount.
"""
from decimal import Decimal

from processing.models import Transaction
from processing.source_readers.base import BaseSourceReader


class TruistCreditCardReader(BaseSourceReader):
    def apply_sign(self, amount: Decimal, type_hint: str, txn: Transaction) -> Decimal:
        sign = self.cfg["sign_by_type"].get(type_hint.strip().casefold())
        if sign is None:
            txn.add_flag("error", "unknown_card_type",
                         f"Unrecognized card Transaction Type {type_hint!r}; the amount sign was left "
                         "as exported. Check it and correct the amount.", field="amount", clears_on="amount")
            return amount
        return abs(amount) * sign
