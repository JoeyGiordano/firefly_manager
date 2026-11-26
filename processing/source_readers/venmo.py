"""
Venmo reader — UNVERIFIED (no real export was available when written).

Behaviour taken from the earlier Grist workflow notes:
  * Datetime is shifted by cfg['datetime_offset_hours'] (default -4).
  * Description = '{note} - {from} --> {to}'.
  * Rows without an ID (the statement's balance/summary rows) are SKIPPED
    WITH A VISIBLE REASON instead of blindly dropping 'first/last row'.
  * A payment funded by an external account also yields a generated transfer.
Confirm against a real export, then enable the source in settings.py.
"""
from __future__ import annotations

from processing.models import Transaction
from processing.normalization import NormalizationError, clean_text, money_str, parse_datetime
from processing.source_readers.base import BaseSourceReader, ReadResult
import settings


class VenmoReader(BaseSourceReader):
    def skip_reason(self, row: dict) -> str | None:
        if not self.get(row, "external_id").strip():
            return "No transaction ID (likely a balance/summary row, not a payment)"
        return None

    def build_description(self, row: dict) -> str:
        return clean_text(self.cfg["description_template"].format(
            note=clean_text(self.get(row, "note")),
            **{"from": clean_text(self.get(row, "from")), "to": clean_text(self.get(row, "to"))}))

    def fill_dates(self, t: Transaction, row: dict) -> None:
        raw = self.get(row, "date")
        try:
            dt = parse_datetime(raw, self.cfg["date_formats"], self.cfg.get("datetime_offset_hours", 0))
        except NormalizationError as e:
            t.add_flag("info", "date_parse", str(e), field="date", clears_on="date")
            return
        t.date = dt.strftime(settings.DATE_DISPLAY_FORMAT)
        t.time = dt.strftime("%H:%M:%S")
        t.posted_date = t.date

    def row_to_transaction(self, n: int, row: dict, filename: str) -> Transaction:
        t = super().row_to_transaction(n, row, filename)
        funding = clean_text(self.get(row, "funding_source"))
        t.source_extra["funding_source"] = funding
        if self.cfg.get("clear_notes", True):
            t.notes = ""
        return t

    def post_process(self, res: ReadResult) -> None:
        ignore = {v.casefold() for v in self.cfg["funding_ignore_values"]}
        generated: list[Transaction] = []
        for t in res.transactions:
            funding = t.source_extra.get("funding_source", "")
            if t.amount is None or t.amount >= 0 or funding.casefold() in ignore:
                continue
            g = Transaction(source_key=t.source_key, filename=t.filename, row_number=t.row_number,
                            source_row=dict(t.source_row), generated=True, date=t.date, time=t.time,
                            posted_date=t.posted_date, amount=abs(t.amount), currency=t.currency,
                            description=funding, external_id=t.external_id + self.cfg["funding_external_id_suffix"],
                            source_type=self.cfg["funding_payment_method"], notes="")
            g.source_extra = {"funding_for": t.external_id, "payment_method": self.cfg["funding_payment_method"]}
            target = next((name for key, name in self.cfg["funding_source_accounts"].items()
                           if key.casefold() in funding.casefold()), None)
            g.hints = {"txn_type": "transfer", "other_account_name": target,
                       "reason": f"Venmo pulled funds from '{funding}'", "kind": "venmo_funding"}
            if not target:
                g.add_flag("warning", "funding_unmapped",
                           f"Funding source '{funding}' is not mapped to a Firefly account "
                           "(settings.SOURCES['venmo']['funding_source_accounts']). Choose the account "
                           "or exclude this generated transfer.", field="other_account_id",
                           clears_on="other_account_id")
            g.normalized = {"date": g.date, "posted_date": g.posted_date, "amount": money_str(g.amount),
                            "description": g.description, "merchant": "", "external_id": g.external_id}
            generated.append(g)
        res.transactions.extend(generated)
        if generated:
            res.notes.append(f"{len(generated)} funding transfer(s) generated from Funding Source values.")
